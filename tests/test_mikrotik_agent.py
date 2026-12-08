"""Tes agent MikroTik dengan router tiruan (tanpa router asli, tanpa AI, tanpa WhatsApp).

Jalankan:  python -m pytest tests/test_mikrotik_agent.py -q
"""
from __future__ import annotations
import copy

import pytest

from mikrotik_agent import agent, checks, config, routeros


class FakeApi:
    """Tiruan librouteros.Api: path(...) → list baris, __call__('/ping') → balasan ping."""

    def __init__(self):
        self.data = {
            ("system", "identity"): [{"name": "RB-Kantor"}],
            ("system", "resource"): [{"cpu-load": 12, "free-memory": 200_000_000, "total-memory": 256_000_000,
                                      "free-hdd-space": 10_000_000, "total-hdd-space": 16_000_000,
                                      "uptime": "3d4h5m6s", "version": "7.15.2 (stable)", "board-name": "hEX"}],
            ("system", "health"): [{"name": "cpu-temperature", "value": "48", "type": "C"}],
            ("interface",): [
                {"name": "ether1", "type": "ether", "running": True, "disabled": False, "rx-byte": 1_000_000, "tx-byte": 500_000, "comment": "ISP"},
                {"name": "ether2", "type": "ether", "running": True, "disabled": False, "rx-byte": 100, "tx-byte": 100},
                {"name": "ether5", "type": "ether", "running": False, "disabled": False, "rx-byte": 0, "tx-byte": 0},
            ],
            ("tool", "netwatch"): [{"host": "192.168.88.10", "status": "up", "comment": "Server", "disabled": False}],
            ("ip", "route"): [{"dst-address": "0.0.0.0/0", "gateway": "10.0.0.1", "active": True, "disabled": False, "distance": 1}],
            ("ip", "dhcp-server", "lease"): [{"status": "bound"}, {"status": "bound"}, {"status": "waiting"}],
            ("log",): [{".id": "*10", "time": "10:00:00", "topics": "system,info", "message": "router started"}],
        }
        self.ping_loss = 0
        self.ping_rtt = "12ms345us"
        self.dead = set()  # alamat yang tidak membalas ping

    def path(self, *p):
        return copy.deepcopy(self.data[p])

    def __call__(self, cmd, **kw):
        assert cmd == "/ping"
        recv = 0 if self.ping_loss >= 100 or kw["address"] in self.dead else 4
        return [{"seq": 0, "host": kw["address"]},
                {"sent": 4, "received": recv, "packet-loss": self.ping_loss, "avg-rtt": self.ping_rtt}]

    def iface(self, name):
        return next(i for i in self.data[("interface",)] if i["name"] == name)


@pytest.fixture(autouse=True)
def _cfg(monkeypatch):
    monkeypatch.setattr(config, "AI_ENABLED", False)
    monkeypatch.setattr(config, "CONFIRM_POLLS", 2)
    monkeypatch.setattr(config, "PING_TARGETS", ["8.8.8.8", "1.1.1.1"])
    monkeypatch.setattr(config, "WATCH_INTERFACES", [])
    monkeypatch.setattr(config, "WAN_CAPACITY", {"ether1": 100.0})


def _poll(state, api, ts):
    snap = routeros.collect(api)
    snap["ts"] = ts
    return agent.poll(state, dry_run=True, snap=snap)


def test_parse_duration():
    assert routeros.parse_duration("1w2d3h4m5s") == 604800 + 2 * 86400 + 3 * 3600 + 4 * 60 + 5
    assert routeros.parse_duration("12ms345us") == pytest.approx(0.012345)
    assert routeros.parse_duration("2d01:02:03") == 2 * 86400 + 3723
    assert routeros.parse_duration("") is None


def test_snapshot_parsing():
    snap = routeros.collect(FakeApi())
    assert snap["errors"] == {}
    assert snap["identity"] == "RB-Kantor"
    assert snap["resource"]["mem_free_pct"] == pytest.approx(78.1)
    assert snap["ping"]["8.8.8.8"]["avg_ms"] == pytest.approx(12.3)
    assert snap["health"] == {"cpu-temperature": 48.0}
    assert snap["dhcp"]["total"] == 3 and snap["dhcp"]["bound"] == 2


def test_healthy_router_sends_nothing():
    api, state = FakeApi(), {}
    for t in (0, 60, 120):
        r = _poll(state, api, t)
        assert r["message"] is None
    # ether5 tidak pernah up → tidak masuk baseline
    assert "ether5" not in state["known_up"]


def test_outage_confirm_then_recover():
    api, state = FakeApi(), {}
    _poll(state, api, 0)
    api.iface("ether1")["running"] = False
    api.ping_loss = 100

    r1 = _poll(state, api, 60)
    assert r1["message"] is None, "harus menunggu konfirmasi polling ke-2"

    r2 = _poll(state, api, 120)
    assert set(r2["new"]) == {"iface_down:ether1", "internet_down"}
    assert "INTERNET PUTUS" in r2["message"] and "ether1 (ISP)" in r2["message"]
    assert state["active"]["iface_down:ether1"]["severity"] == "kritis"  # WAN → kritis

    r3 = _poll(state, api, 180)
    assert r3["message"] is None  # tidak spam

    api.iface("ether1")["running"] = True
    api.ping_loss = 0
    r4 = _poll(state, api, 600)
    assert set(r4["recovered"]) == {"iface_down:ether1", "internet_down"}
    assert "Pulih" in r4["message"] and "9 menit" in r4["message"]  # sejak terdeteksi pertama (t=60)
    assert len(state["history"]) == 2


def test_reminder_after_remind_minutes(monkeypatch):
    monkeypatch.setattr(config, "REMIND_MIN", 30)
    api, state = FakeApi(), {}
    api.data[("system", "resource")][0]["cpu-load"] = 97
    _poll(state, api, 0)
    assert "cpu_high" in _poll(state, api, 60)["new"]
    assert _poll(state, api, 120)["message"] is None
    r = _poll(state, api, 60 + 30 * 60)
    assert "cpu_high" in r["reminders"] and "Masih bermasalah" in r["message"]


def test_login_burst_and_reboot_are_events():
    api, state = FakeApi(), {}
    _poll(state, api, 0)
    api.data[("log",)] += [
        {".id": f"*{0x20 + i:X}", "message": f"login failure for user admin from 45.1.2.{i % 2} via winbox"}
        for i in range(6)
    ]
    api.data[("system", "resource")][0]["uptime"] = "2m"
    r = _poll(state, api, 60)
    assert set(r["events"]) == {"login_fail_burst", "rebooted"}
    assert "45.1.2.0 (3x)" in r["message"]
    # log yang sama tidak dihitung dua kali
    assert "login_fail_burst" not in _poll(state, api, 120)["events"]


def test_unreachable_does_not_fake_recovery(monkeypatch):
    api, state = FakeApi(), {}
    api.data[("system", "resource")][0]["cpu-load"] = 97
    _poll(state, api, 0)
    _poll(state, api, 60)
    assert "cpu_high" in state["active"]

    down = {"ts": 120, "time": "x", "errors": {}, "unreachable": "TimeoutError: timed out"}
    agent.poll(state, dry_run=True, snap=dict(down))
    r = agent.poll(state, dry_run=True, snap={**down, "ts": 180})
    assert "router_unreachable" in r["new"]
    assert "cpu_high" in state["active"], "masalah lain tidak boleh dianggap pulih saat router tak terjangkau"


def test_failover_and_wan_utilization():
    api, state = FakeApi(), {}
    api.data[("ip", "route")] = [
        {"dst-address": "0.0.0.0/0", "gateway": "10.0.0.1", "active": False, "disabled": False, "distance": 1},
        {"dst-address": "0.0.0.0/0", "gateway": "10.9.9.1", "active": True, "disabled": False, "distance": 2},
    ]
    snap = routeros.collect(api); snap["ts"] = 0
    checks.evaluate(snap, state)
    api.iface("ether1")["rx-byte"] += 95_000_000 / 8 * 60  # 95 Mbps selama 60 dtk
    snap = routeros.collect(api); snap["ts"] = 60
    issues, metrics = checks.evaluate(snap, state)
    assert "failover_active" in issues
    assert "wan_util:ether1" in issues
    assert metrics["rates"]["ether1"]["rx_bps"] == pytest.approx(95_000_000, rel=0.01)


def test_group_gets_only_outage_and_recovery(monkeypatch):
    monkeypatch.setattr(config, "ALERT_GROUP", "120363000000000000@g.us")
    monkeypatch.setattr(config, "ALERT_GROUP_LEVEL", "kritis")
    sent = []
    monkeypatch.setattr(agent, "_send", lambda m, d, g=False: (sent.append((g, m)) or True))
    api, state = FakeApi(), {}
    _poll(state, api, 0)
    api.data[("system", "resource")][0]["cpu-load"] = 97      # peringatan → tidak ke grup
    _poll(state, api, 60); r = _poll(state, api, 120)
    assert "cpu_high" in r["new"] and r["group_message"] is None
    api.iface("ether1")["running"] = False                     # WAN mati → kritis → ke grup
    api.ping_loss = 100
    _poll(state, api, 180); r = _poll(state, api, 240)
    assert "Info gangguan" in r["group_message"] and "INTERNET PUTUS" in r["group_message"]
    assert "CPU" not in r["group_message"]
    _poll(state, api, 300)                                     # tidak ada pengingat ke grup
    api.iface("ether1")["running"] = True
    api.ping_loss = 0
    r = _poll(state, api, 900)
    assert "normal kembali" in r["group_message"]
    group_msgs = [m for g, m in sent if g]
    assert len(group_msgs) == 2

    sent.clear()
    monkeypatch.setattr(config, "ALERT_GROUP", "")             # grup belum diatur → tidak ada kiriman grup
    agent.deliver(state, "x", dry_run=False, group=True)
    assert sent == []


def test_outbox_retries_when_send_fails(monkeypatch):
    sent = []
    results = iter([False, True, True])
    monkeypatch.setattr(agent, "_send", lambda m, d, g=False: (sent.append(m) or next(results)))
    state = {}
    agent.deliver(state, "pesan 1", dry_run=False)
    assert len(state["outbox"]) == 1
    agent.deliver(state, None, dry_run=False)
    assert state["outbox"] == [] and "pesan 1" in sent[-1]


# ── pemakaian bandwidth per perangkat & tanya-jawab ────────────────────────
def _conn(cid, src, dst, up, down):
    return {".id": cid, "src-address": src, "dst-address": dst, "orig-bytes": up, "repl-bytes": down}


def test_usage_delta_counts_lan_to_internet_only():
    api = FakeApi()
    api.data[("ip", "firewall", "connection")] = [
        _conn("*1", "192.168.3.25:5000", "142.250.1.1:443", 1_000, 50_000),
        _conn("*2", "192.168.3.30:6000", "192.168.3.1:53", 10, 10),   # LAN→router: diabaikan
        _conn("*3", "36.1.2.3:4000", "192.168.3.25:80", 10, 10),      # masuk dari internet: diabaikan
    ]
    first = routeros.conn_sample(api)
    assert set(first) == {"*1"}
    assert routeros.usage_delta(None, first) == {}  # sampel pertama hanya patokan

    api.data[("ip", "firewall", "connection")] = [
        _conn("*1", "192.168.3.25:5000", "142.250.1.1:443", 3_000, 1_050_000),
        _conn("*4", "192.168.3.40:7000", "1.1.1.1:443", 500, 9_000),  # koneksi baru: dihitung penuh
    ]
    delta = routeros.usage_delta(first, routeros.conn_sample(api))
    assert delta["192.168.3.25"] == [1_000_000, 2_000]
    assert delta["192.168.3.40"] == [9_000, 500]


def test_daily_report_lists_top_devices(monkeypatch):
    monkeypatch.setattr(agent, "_USAGE", {"prev": None, "ts": 0.0})
    api, state = FakeApi(), {}
    api.data[("ip", "dhcp-server", "lease")] = [{"address": "192.168.3.25", "host-name": "Laptop-Budi", "status": "bound"}]
    api.data[("ip", "address")] = [{"address": "192.168.3.1/24", "interface": "bridge"}]

    def poll_with_conns(down, ts):
        api.data[("ip", "firewall", "connection")] = [_conn("*1", "192.168.3.25:5000", "8.8.4.4:443", 10, down)]
        snap = routeros.collect(api)
        snap.update(ts=ts, conn_sample=routeros.conn_sample(api), device_names=routeros.device_names(api))
        agent.poll(state, dry_run=True, snap=snap)

    poll_with_conns(0, 0)
    poll_with_conns(3_000_000_000, 300)
    assert state["daily"]["devices"]["192.168.3.25"][:2] == [3_000_000_000, 0]
    assert state["daily"]["devices"]["192.168.3.25"][2] == "Laptop-Budi"

    monkeypatch.setattr(agent, "take_snapshot", lambda *a, **k: {**routeros.collect(api), "ts": 400})
    msg = agent.report(state, dry_run=True)
    assert "Laptop-Budi (192.168.3.25): ↓3.00 GB" in msg


def test_basic_answer_without_ai(monkeypatch):
    from mikrotik_agent import ask
    api = FakeApi()
    api.data[("ip", "dhcp-server", "lease")] = [{"address": "192.168.3.30", "comment": "Kasir", "mac-address": "CC:DD", "status": "bound"}]
    monkeypatch.setattr(routeros, "connect", lambda: api)
    monkeypatch.setattr(agent, "load_state", lambda: {})
    assert "Status RB-Kantor" in ask.basic_answer("status")
    assert "Kasir — 192.168.3.30" in ask.basic_answer("cari kasir")
    assert "loss 0%" in ask.basic_answer("ping google.com")
    assert "bahasa sehari-hari" in ask.answer("menu")
    assert ask.ping("google.com; /system reboot") == "Alamat tidak valid."


# ── pengatur bandwidth lewat WhatsApp (#bw) ────────────────────────────────
class FakeQueues(list):
    """Tiruan Path /queue/simple: bisa di-iterasi + add/update/remove."""
    def __init__(self, store):
        super().__init__(copy.deepcopy(store))
        self.store = store

    def add(self, **kw):
        row = {".id": f"*Q{len(self.store) + 1}", **kw}
        before = kw.get("place-before")
        idx = next((i for i, r in enumerate(self.store) if r[".id"] == before), len(self.store))
        self.store.insert(idx, row)
        return row[".id"]

    def update(self, **kw):
        row = next(r for r in self.store if r[".id"] == kw[".id"])
        row.update({k: v for k, v in kw.items() if k != ".id"})

    def remove(self, *ids):
        self.store[:] = [r for r in self.store if r[".id"] not in ids]


@pytest.fixture
def bw(monkeypatch, tmp_path):
    from mikrotik_agent import bandwidth
    api = FakeApi()
    api.data[("ip", "address")] = [{"address": "192.168.3.1/24", "interface": "bridge"},
                                   {"address": "10.0.0.2/30", "interface": "ether1"}]
    api.data[("ip", "dhcp-server", "lease")] = [{"address": "192.168.3.25", "host-name": "Laptop-Budi", "status": "bound"}]
    api.data[("ip", "firewall", "filter")] = [{"action": "fasttrack-connection", "disabled": False}]
    queues = [{".id": "*1", "name": "Manual-Kasir", "target": "192.168.3.30/32", "max-limit": "1000000/2000000", "comment": ""}]
    orig_path = api.path
    api.path = lambda *p: FakeQueues(queues) if p == ("queue", "simple") else orig_path(*p)
    used = {}

    def fake_connect(username=None, password=None):
        used["user"] = username
        return api
    monkeypatch.setattr(routeros, "connect", fake_connect)
    monkeypatch.setattr(config, "BW_ENABLED", True)
    monkeypatch.setattr(config, "BW_PIN", "482913")
    monkeypatch.setattr(config, "BW_PASSWORD", "x")
    monkeypatch.setattr(config, "BW_USER", "bw-control")
    monkeypatch.setattr(config, "BW_ALLOWED", ["6281384832026"])
    monkeypatch.setattr(config, "LOG_DIR", str(tmp_path))
    bandwidth._pending.clear(); bandwidth._fails.clear(); bandwidth._locked_until = 0.0
    return bandwidth, queues, used


ME = ["6281384832026"]


def test_bw_normal_text_is_never_a_command(bw, monkeypatch):
    import time as _time
    monkeypatch.setattr(_time, "sleep", lambda s: None)
    bandwidth, queues, _ = bw
    for text in ["batas 192.168.3.25 2M", "bw 482913 batas 192.168.3.25 2M", "ya", "ya 1234", "tolong batasi laptop budi"]:
        assert bandwidth.handle(text, ME) is None
    from mikrotik_agent import ask
    for text in ["halo, internet lagi lemot ya?", "tolong batasi laptop budi", "ya 1234"]:
        reply = ask.answer(text, ME)
        assert "Konfirmasi" not in reply                      # pertanyaan dijawab, tidak pernah mengubah apa pun
    assert len(queues) == 1 and queues[0]["name"] == "Manual-Kasir"


def test_bw_full_flow_add_then_remove(bw):
    bandwidth, queues, used = bw
    reply = bandwidth.handle("#bw 482913 batas 192.168.3.25 2M/5M", ME)
    assert "Konfirmasi" in reply and "Laptop-Budi" in reply and "FastTrack" in reply
    assert len(queues) == 1, "belum boleh berubah sebelum konfirmasi"
    code = bandwidth._pending[ME[0]]["code"]

    assert "Kode salah" in bandwidth.handle("ya 0000" if code != "0000" else "ya 1111", ME)
    assert len(queues) == 1
    done = bandwidth.handle(f"YA {code}", ME)
    assert "✅" in done and used["user"] == "bw-control"
    q = queues[0]  # diletakkan paling atas
    assert q["target"] == "192.168.3.25/32" and q["max-limit"] == "2000000/5000000"
    assert q["comment"].startswith("dibuat-bot-wa")

    # ubah batas (update queue yang sama, tidak menambah baru)
    bandwidth.handle("#bw 482913 batas 192.168.3.25 10M", ME)
    bandwidth.handle(f"ya {bandwidth._pending[ME[0]]['code']}", ME)
    assert len(queues) == 2 and queues[0]["max-limit"] == "10000000/10000000"
    assert "Laptop-Budi" in bandwidth.handle("#bw 482913 daftar", ME)

    bandwidth.handle("#bw 482913 hapus 192.168.3.25", ME)
    bandwidth.handle(f"ya {bandwidth._pending[ME[0]]['code']}", ME)
    assert [r["name"] for r in queues] == ["Manual-Kasir"]


def test_bw_safety_rules(bw, monkeypatch):
    bandwidth, queues, _ = bw
    # nomor lain & grup ditolak
    assert "tidak diizinkan" in bandwidth.handle("#bw 482913 batas 192.168.3.25 2M", ["6289999"])
    assert "chat pribadi" in bandwidth.handle("#bw 482913 batas 192.168.3.25 2M", ME, channel="group")
    # IP router sendiri, IP publik, IP di luar LAN, queue manual
    assert "router sendiri" in bandwidth.handle("#bw 482913 batas 192.168.3.1 2M", ME)
    assert "bukan IP jaringan lokal" in bandwidth.handle("#bw 482913 batas 8.8.8.8 2M", ME)
    assert "tidak berada di jaringan LAN" in bandwidth.handle("#bw 482913 batas 172.16.5.5 2M", ME)
    assert "queue manual" in bandwidth.handle("#bw 482913 batas 192.168.3.30 2M", ME)
    # kecepatan aneh
    assert "tidak valid" in bandwidth.handle("#bw 482913 batas 192.168.3.25 5X", ME)
    assert "tidak valid" in bandwidth.handle("#bw 482913 batas 192.168.3.25 10k", ME)   # < 64k
    # konfirmasi kedaluwarsa
    bandwidth.handle("#bw 482913 batas 192.168.3.25 2M", ME)
    bandwidth._pending[ME[0]]["expires"] = 0
    assert "kedaluwarsa" in bandwidth.handle(f"ya {bandwidth._pending[ME[0]]['code']}", ME)
    # batal
    bandwidth.handle("#bw 482913 batas 192.168.3.25 2M", ME)
    assert "Dibatalkan" in bandwidth.handle("batal", ME)
    assert len(queues) == 1


def test_bw_pin_lockout(bw):
    bandwidth, queues, _ = bw
    assert "sisa 2" in bandwidth.handle("#bw 111111 daftar", ME)
    assert "sisa 1" in bandwidth.handle("#bw 222222 daftar", ME)
    assert "dikunci" in bandwidth.handle("#bw 333333 daftar", ME)
    assert "terkunci" in bandwidth.handle("#bw 482913 daftar", ME), "PIN benar pun ditolak saat terkunci"


def test_bw_disabled_by_default(bw, monkeypatch):
    bandwidth, _, _ = bw
    monkeypatch.setattr(config, "BW_ENABLED", False)
    assert "belum diaktifkan" in bandwidth.handle("#bw 482913 daftar", ME)


def test_help_hides_bw_for_question_only_numbers(bw):
    from mikrotik_agent import ask
    owner = ask.answer("menu", ME)
    other = ask.answer("menu", ["6281372246963"])
    assert "#bw" in owner
    assert "#bw" not in other and "status" in other
    # nomor tambahan tetap tidak bisa mengatur bandwidth
    assert "tidak diizinkan" in ask.answer("#bw 482913 daftar", ["6281372246963"]).lower()


# ── tanya pintar tanpa AI ──────────────────────────────────────────────────
@pytest.fixture
def smart_env(monkeypatch):
    import time as _time
    from mikrotik_agent import ask, smart
    api = FakeApi()
    api.data[("ip", "dhcp-server", "lease")] = [
        {"address": "192.168.3.25", "host-name": "Laptop-Budi", "mac-address": "AA:BB", "status": "bound"},
        {"address": "192.168.3.30", "comment": "Kasir Depan", "mac-address": "CC:DD", "status": "bound"},
        {"address": "192.168.3.40", "host-name": "HP-Sinta", "mac-address": "EE:FF", "status": "waiting"},
    ]
    api.data[("ip", "address")] = [{"address": "192.168.3.1/24", "interface": "bridge"}]
    api.data[("queue", "simple")] = [{"name": "WA-BW 192.168.3.25", "target": "192.168.3.25/32",
                                       "max-limit": "2000000/5000000", "comment": "dibuat-bot-wa Laptop-Budi"}]
    conns = iter([
        [_conn("*1", "192.168.3.25:5000", "142.250.1.1:443", 0, 0)],
        [_conn("*1", "192.168.3.25:5000", "142.250.1.1:443", 500_000, 40_000_000)],
    ] * 20)
    orig = api.path

    def path(*p):
        if p == ("ip", "firewall", "connection"):
            return next(conns)
        if p == ("interface",):
            rows = orig(*p)
            rows[0]["rx-byte"] = api.iface("ether1")["rx-byte"]
            api.iface("ether1")["rx-byte"] += 45_000_000   # ±90 Mbps di jeda 4 detik
            return rows
        return orig(*p)
    api.path = path
    monkeypatch.setattr(routeros, "connect", lambda *a, **k: api)
    monkeypatch.setattr(_time, "sleep", lambda s: None)
    t = iter(range(1_000_000, 2_000_000, 4))
    monkeypatch.setattr(smart.time, "time", lambda: next(t))
    state = {"daily": {"since": 0, "devices": {"192.168.3.25": [3e9, 2e8, "Laptop-Budi"],
                                                "192.168.3.30": [1e8, 1e7, "Kasir Depan"]}},
             "history": [{"key": "internet_down", "severity": "kritis", "msg": "INTERNET PUTUS",
                          "start": "2026-01-01T10:00", "end": "2026-01-01T10:12", "duration_min": 12}]}
    monkeypatch.setattr(agent, "load_state", lambda: copy.deepcopy(state))
    return ask, smart, api


def test_smart_understands_everyday_questions(smart_env):
    ask, smart, api = smart_env
    a = ask.answer("kok inetnya lemot bgt?")
    assert "Hasil cek jaringan" in a and "hampir penuh" in a and "Laptop-Budi" in a
    assert "#bw" not in a                       # bukan nomor pemilik → tanpa petunjuk #bw
    assert "Status RB-Kantor" in ask.answer("internet aman?")
    assert "Laptop-Budi" in ask.answer("siapa yang paling boros?")
    assert "3.00 GB" in ask.answer("pemakaian hari ini")
    assert "Perangkat terhubung: 2" in ask.answer("berapa perangkat yang konek?")
    assert "sudah menyala 3d4h5m6s" in ask.answer("kapan router terakhir restart?")
    assert "CPU: 12%" in ask.answer("cpu berapa")
    assert "bisa* menjangkau youtube.com" in ask.answer("bisa buka youtube?")
    assert "Internet putus 1 kali" in ask.answer("riwayat gangguan")
    assert "10.0.0.1" in ask.answer("pakai isp apa?")
    assert "WA-BW 192.168.3.25" in ask.answer("siapa saja yang dibatasi?")


def test_smart_device_questions(smart_env):
    ask, smart, api = smart_env
    a = ask.answer("laptop budi pakai berapa hari ini?")
    assert "*Laptop-Budi*" in a and "3.00 GB" in a and "↑2.0 Mbps ↓5.0 Mbps" in a
    assert "Kasir Depan" in ask.answer("kasir")
    assert "tidak terhubung" in ask.answer("hp sinta online gak?")
    assert "*Laptop-Budi*" in ask.answer("192.168.3.25 lagi ngapain")


def test_smart_stays_silent_on_chatter(smart_env):
    ask, smart, api = smart_env
    for chat in ("nanti saya ke kantor", "ok", "siap pak", "barangnya sudah dikirim besok pagi"):
        assert ask.answer(chat) == "", chat
    assert "belum paham" in ask.answer("apakah besok hujan?")
    assert "Halo" in ask.answer("halo")


def test_monitored_device_tplink_down_and_question(smart_env, monkeypatch):
    ask, smart, api = smart_env
    monkeypatch.setattr(config, "DEVICES", {"BVR LT 1": "192.168.3.5", "BVR LT 2": "192.168.3.6"})
    monkeypatch.setattr(config, "ALERT_GROUP", "123@g.us")
    state = {}
    _poll(state, api, 0)
    api.dead.add("192.168.3.5")
    assert _poll(state, api, 60)["message"] is None          # tunggu konfirmasi
    r = _poll(state, api, 120)
    assert "device_down:BVR LT 1" in r["new"]
    assert "BVR LT 1 (192.168.3.5) MATI" in r["message"] and "BVR LT 1" in r["group_message"]
    a = ask.answer("BVR LT 1 gimana?")
    assert "*BVR LT 1*" in a and "MATI" in a
    assert "*BVR LT 2*" in ask.answer("bvr lt 2") and "menyala" in ask.answer("bvr lt 2")
    s = ask.answer("internet aman?")
    assert "BVR LT 1 🔴" in s and "BVR LT 2 ✅" in s
    api.dead.clear()
    assert "device_down:BVR LT 1" in _poll(state, api, 180)["recovered"]


def test_hourly_report_and_closing_report(monkeypatch):
    from datetime import datetime as dt
    monkeypatch.setattr(config, "STATUS_TIMES", ["00-23"])
    monkeypatch.setattr(config, "CLOSING_TIME", "21:00")
    assert len(agent._slots()) == 24
    state = {}
    assert agent.status_due(state, dt(2026, 12, 8, 14, 0)) == "14:00"
    state["status_sent"]["14:00"] = "2026-12-08"
    assert agent.status_due(state, dt(2026, 12, 8, 14, 30)) is None       # 1x per jam
    assert agent.status_due(state, dt(2026, 12, 8, 15, 2)) == "15:00"
    late = {}                                                              # PC baru menyala 21:10
    assert agent.status_due(late, dt(2026, 12, 8, 21, 10)) == "21:00"    # hanya jam terakhir
    assert agent.closing_due({}, dt(2026, 12, 8, 20, 59)) is None
    st = {}
    assert agent.closing_due(st, dt(2026, 12, 8, 21, 0)) == "21:00"
    st["closing_sent"]["21:00"] = "2026-12-08"
    assert agent.closing_due(st, dt(2026, 12, 8, 21, 5)) is None
    assert agent.closing_due({}, dt(2026, 12, 8, 23, 30)) is None         # terlewat jauh → tidak dikirim

    api = FakeApi()
    monkeypatch.setattr(routeros, "connect", lambda *a, **k: api)
    sent = []
    monkeypatch.setattr(agent, "_send", lambda m, d, g=False: (sent.append((g, m)) or True))
    devs = {f"192.168.3.{i}": [i * 1e8, 1e7, f"PC-{i:02d}"] for i in range(10, 25)}   # 15 perangkat
    state = {"daily": {"since": 0, "devices": copy.deepcopy(devs)}, "hourly": {"since": 0, "devices": devs}}
    msg = agent.send_status(state, "14:00")
    assert "Laporan jaringan jam 14:00 — RB-Kantor" in msg and "Perangkat terhubung sekarang: *2*" in msg
    assert "🥇 PC-24 — 192.168.3.24" in msg and "10. PC-15 — 192.168.3.15" in msg and "PC-14" not in msg
    assert sent[-1] == (False, msg)                                        # ke nomor pemilik
    assert state["hourly"]["devices"] == {}                                # hitungan jam baru

    monkeypatch.setattr(config, "ALERT_GROUP", "123@g.us")
    msg = agent.send_closing(state, "21:00")
    assert "Laporan tutup operasional" in msg and "Peringkat 10 pemakai terbanyak hari ini" in msg
    assert "memakai internet hari ini: *15*" in msg and "🥇 PC-24" in msg
    assert sent[-1] == (True, msg)                                         # ke grup


# ── keamanan & kontrol: perangkat baru, perubahan setting, kuota, tawaran, bulanan ──
def test_new_device_and_config_change_alerts():
    api, state = FakeApi(), {}
    api.data[("ip", "dhcp-server", "lease")] = [{"address": "192.168.3.25", "host-name": "Laptop-Budi",
                                                  "mac-address": "aa:bb:cc:00:00:01", "status": "bound"}]
    assert _poll(state, api, 0)["message"] is None                     # perangkat lama = baseline
    api.data[("ip", "dhcp-server", "lease")].append({"address": "192.168.3.77", "host-name": "Redmi-Note",
                                                      "mac-address": "aa:bb:cc:00:00:99", "status": "bound"})
    api.data[("log",)] += [
        {".id": "*11", "time": "10:05:00", "topics": "system,info",
         "message": "filter rule added by winbox-3.40/tcp-msg(winbox):admin@192.168.3.5 (/ip firewall filter add)"},
        {".id": "*12", "time": "10:05:10", "topics": "system,info",
         "message": "simple queue added by api:bw-control@192.168.3.10/action:5 (/queue simple add)"},
    ]
    r = _poll(state, api, 60)
    assert "Perangkat BARU" in r["message"] and "Redmi-Note (192.168.3.77" in r["message"]
    assert "Pengaturan router DIUBAH" in r["message"] and "admin@192.168.3.5" in r["message"]
    assert "bw-control" not in r["message"]                            # perubahan oleh bot tidak dilaporkan 2x
    assert state["new_devices"][-1]["ip"] == "192.168.3.77"
    assert _poll(state, api, 120)["message"] is None                   # tidak berulang


def test_quota_alert_and_offer_accepted_with_code(bw, monkeypatch):
    bandwidth, queues, used = bw
    from mikrotik_agent import ask
    monkeypatch.setattr(config, "QUOTA_GB", 10)
    bandwidth._offers.clear(); bandwidth._offered.clear()
    sent_dm = []
    monkeypatch.setattr("mikrotik_agent.notify.send_dm_via_bot", lambda m, n: (sent_dm.append((m, n)) or True))
    monkeypatch.setattr(agent, "_send", lambda m, d, g=False: True)
    api = FakeApi()
    state = {}
    agent._daily(state, 1)["devices"]["192.168.3.25"] = [11e9, 1e8, "Laptop-Budi"]
    snap = routeros.collect(api); snap["ts"] = 0
    r = agent.poll(state, dry_run=False, snap=snap)
    assert "quota:192.168.3.25" in r["events"] and "11.10 GB" in r["message"]
    assert "chat pribadi dari nomor bot" in r["message"]
    assert len(sent_dm) == 1 and sent_dm[0][1] == ["6281384832026"]
    offer = sent_dm[0][0]
    assert "Saran pembatasan" in offer and "↑2.0 Mbps ↓5.0 Mbps" in offer
    code = next(c for c in bandwidth._offers)
    assert ask.answer(f"ya {code}", ["6281372246963"]) == "" and len(queues) == 1   # nomor lain: diam, tidak berlaku
    assert code in bandwidth._offers
    assert ask.answer("ya 0000", ME) == ""                                           # kode asal: diam
    reply = ask.answer(f"ya {code}", ME)
    assert "✅" in reply and any(q["target"] == "192.168.3.25/32" for q in queues)
    # 2x poll lagi: tidak ada alert/tawaran ulang di periode yang sama
    snap = routeros.collect(api); snap["ts"] = 60
    assert agent.poll(state, dry_run=False, snap=snap)["message"] is None and len(sent_dm) == 1


def test_monthly_isp_report(monkeypatch):
    from datetime import datetime as dt
    api, state = FakeApi(), {}
    _poll(state, api, dt(2026, 11, 10, 9, 0).timestamp())
    api.ping_loss = 100
    api.iface("ether1")["running"] = False
    for i in range(1, 4):
        _poll(state, api, dt(2026, 11, 10, 9, i).timestamp())
    api.ping_loss = 0
    api.iface("ether1")["running"] = True
    _poll(state, api, dt(2026, 11, 10, 9, 20).timestamp())
    mo = state["monthly"]["2026-11"]
    assert mo["outages"] == 1 and mo["outage_min"] == 19 and mo["polls"] == 5 and mo["down_polls"] == 3
    msg = agent.monthly_message("2026-11", mo, "RB-Kantor")
    assert "November 2026" in msg and "Internet putus: *1x*" in msg and "40.00%" in msg
    assert agent.monthly_due(state, dt(2026, 12, 1, 7, 0)) is None             # sebelum jam 08:00
    assert agent.monthly_due(state, dt(2026, 12, 1, 8, 0)) == "2026-11"
    state["monthly_sent"] = "2026-11"
    assert agent.monthly_due(state, dt(2026, 12, 5, 8, 0)) is None


def test_smart_security_questions(smart_env):
    ask, smart, api = smart_env
    import mikrotik_agent.agent as ag
    st = {"new_devices": [{"mac": "AA", "ip": "192.168.3.77", "name": "Redmi-Note",
                           "time": dt_now_iso()}],
          "history": [{"key": "config_changed", "severity": "peringatan", "start": "2026-12-08T10:05",
                       "msg": "⚙️ Pengaturan router DIUBAH: 10:05:00 filter rule added by admin"}],
          "monthly": {}}
    ag.load_state = lambda: st
    assert "Redmi-Note — 192.168.3.77" in ask.answer("ada perangkat asing gak?")
    assert "filter rule added by admin" in ask.answer("siapa yang ubah setting router?")
    assert "Belum ada data" in ask.answer("laporan bulan ini")


def dt_now_iso():
    from datetime import datetime as dt
    return dt.now().isoformat(timespec="minutes")


def test_offer_when_wan_full(bw):
    bandwidth, queues, used = bw
    bandwidth._offers.clear(); bandwidth._offered.clear()
    top = [{"ip": "192.168.3.25", "name": "Laptop-Budi", "down_bps": 70e6, "up_bps": 1e6}]
    out = agent._make_offers({}, [], {"wan_util:ether1": {}}, {"top_devices": top})
    assert len(out) == 1 and "70% kapasitas" in out[0]
    # pemakai kecil (< 40%) tidak ditawari; IP yang sama tidak ditawari ulang dalam 60 menit
    small = [{"ip": "192.168.3.40", "name": "HP", "down_bps": 10e6, "up_bps": 0}]
    assert agent._make_offers({}, [], {"wan_util:ether1": {}}, {"top_devices": small}) == []
    assert agent._make_offers({}, [], {"wan_util:ether1": {}}, {"top_devices": top}) == []


def test_audit_report_flags_risks():
    from mikrotik_agent import audit
    api = FakeApi()
    api.data[("ip", "service")] = [{"name": "telnet", "port": "23", "disabled": False},
                                   {"name": "winbox", "port": "8291", "disabled": False, "address": ""},
                                   {"name": "api", "port": "8728", "disabled": False, "address": "192.168.3.0/24"}]
    api.data[("user",)] = [{"name": "admin", "group": "full", "disabled": False},
                           {"name": "ai-monitor", "group": "monitor", "address": "192.168.3.10/32"}]
    api.data[("ip", "firewall", "filter")] = [{"chain": "forward", "action": "fasttrack-connection"}]
    api.data[("ip", "firewall", "nat")] = [{"chain": "srcnat", "action": "masquerade", "out-interface": "ether1"}]
    api.data[("ip", "dns")] = [{"servers": "8.8.8.8", "allow-remote-requests": True}]
    api.data[("interface", "pppoe-client")] = [{"name": "pppoe-out1", "interface": "ether1", "user": "rahasia123@isp"}]
    text, risks = audit.build_report(api)
    assert "LAPORAN KONFIGURASI ROUTER RB-Kantor" in text and "7.15.2" in text
    joined = "\n".join(risks)
    assert "chain INPUT" in joined and "telnet" in joined and "'admin'" in joined and "winbox bisa diakses" in joined
    assert "DNS menerima" in joined and "FastTrack AKTIF" in text and "Hanya 1 jalur" in joined
    assert "rahasia123" not in text and "rah***" in text


def test_server_monitored_by_tcp_port(monkeypatch):
    import socket
    srv = socket.socket(); srv.bind(("127.0.0.1", 0)); srv.listen(1)
    port = srv.getsockname()[1]
    monkeypatch.setattr(config, "DEVICES", {"Server 5": f"127.0.0.1:{port}", "Server 6": "127.0.0.1:1"})
    api, state = FakeApi(), {}
    _poll(state, api, 0); r = _poll(state, api, 60)
    assert set(k for k in r["new"] if k.startswith("device_down")) == {"device_down:Server 6"}
    assert "port 1 tidak bisa dihubungi" in r["message"]
    srv.close()
