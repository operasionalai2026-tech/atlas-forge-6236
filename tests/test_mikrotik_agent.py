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

    def path(self, *p):
        return copy.deepcopy(self.data[p])

    def __call__(self, cmd, **kw):
        assert cmd == "/ping"
        recv = 0 if self.ping_loss >= 100 else 4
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
    assert snap["dhcp"] == {"total": 3, "bound": 2}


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


def test_outbox_retries_when_send_fails(monkeypatch):
    sent = []
    results = iter([False, True, True])
    monkeypatch.setattr(agent, "_send", lambda m, d: (sent.append(m) or next(results)))
    state = {}
    agent.deliver(state, "pesan 1", dry_run=False)
    assert len(state["outbox"]) == 1
    agent.deliver(state, None, dry_run=False)
    assert state["outbox"] == [] and "pesan 1" in sent[-1]
