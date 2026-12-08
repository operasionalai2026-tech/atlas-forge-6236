"""Ambil snapshot kondisi router lewat RouterOS API (port 8728 / 8729).

Hanya perintah BACA (print) + /ping. Tidak ada perintah yang mengubah
konfigurasi router, jadi aman dipakai dengan user grup read-only.
Tiap bagian dibungkus try/except: satu bagian gagal (mis. /system/health
tidak ada di CHR) tidak menggagalkan seluruh snapshot.
"""
from __future__ import annotations
import ipaddress
import re
import ssl
import time
from datetime import datetime
from typing import Any

from . import config

_DUR_RE = re.compile(r"(\d+(?:\.\d+)?)(w|d|h|ms|us|m|s)")
_DUR_MULT = {"w": 604800, "d": 86400, "h": 3600, "m": 60, "s": 1, "ms": 0.001, "us": 0.000001}


def parse_duration(val: Any) -> float | None:
    """'1w2d3h4m5s' / '12ms345us' / '01:02:03' / '2d01:02:03' → detik (float)."""
    if val is None:
        return None
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).strip()
    if not s:
        return None
    total = 0.0
    m = re.search(r"(\d+):(\d+):(\d+)(?:\.(\d+))?$", s)
    if m:
        total += int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3))
        if m.group(4):
            total += float("0." + m.group(4))
        s = s[: m.start()]
    found = False
    for num, unit in _DUR_RE.findall(s):
        total += float(num) * _DUR_MULT[unit]
        found = True
    if not found and not m:
        try:
            return float(s)
        except ValueError:
            return None
    return total


def _num(val: Any) -> float | None:
    if val is None:
        return None
    if isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return float(val)
    m = re.match(r"-?\d+(?:\.\d+)?", str(val).strip())
    return float(m.group(0)) if m else None


def _bool(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    return str(val).lower() in ("true", "yes")


def _ros_id(val: Any) -> int:
    try:
        return int(str(val).lstrip("*"), 16)
    except (TypeError, ValueError):
        return -1


def connect(username: str | None = None, password: str | None = None):
    """Buka koneksi API (default: user read-only). Import di dalam fungsi supaya tes tak butuh librouteros."""
    from librouteros import connect as ros_connect
    from librouteros.login import plain, token

    kwargs: dict[str, Any] = {
        "username": username or config.USER,
        "password": password if password is not None else config.PASSWORD,
        "port": config.PORT,
        "timeout": config.TIMEOUT,
        "login_method": token if config.LEGACY_LOGIN else plain,
    }
    if config.USE_SSL:
        ctx = ssl.create_default_context()
        # Router umumnya pakai sertifikat self-signed di jaringan lokal.
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        kwargs["ssl_wrapper"] = lambda sock: ctx.wrap_socket(sock, server_hostname=config.HOST)
    return ros_connect(host=config.HOST, **kwargs)


def _rows(api, *path: str) -> list[dict]:
    return [dict(r) for r in api.path(*path)]


def _ping(api, target: str, count: int | None = None) -> dict:
    replies = list(api("/ping", address=target, count=count or config.PING_COUNT))
    summary = replies[-1] if replies else {}
    sent = _num(summary.get("sent")) or 0
    received = _num(summary.get("received")) or 0
    loss = _num(summary.get("packet-loss"))
    if loss is None:
        loss = 100.0 if not sent else round((sent - received) / sent * 100, 1)
    avg = parse_duration(summary.get("avg-rtt"))
    return {
        "sent": int(sent),
        "received": int(received),
        "loss_pct": loss,
        "avg_ms": round(avg * 1000, 1) if avg is not None else None,
    }


# log RouterOS saat pengaturan diubah, mis. "filter rule added by winbox-3.40/tcp-msg(winbox):admin@192.168.3.5"
_CHANGE_RE = re.compile(r"\b(added|changed|removed|moved|enabled|disabled|config changed)\b.*\bby\b", re.I)


def split_target(target: str) -> tuple[str, int | None]:
    """'192.168.3.5:3389' → ('192.168.3.5', 3389); '192.168.3.5' → ('192.168.3.5', None)."""
    t = str(target or "").strip()
    if t.count(":") == 1:
        host, port = t.split(":")
        if port.isdigit():
            return host.strip(), int(port)
    return t, None


def probe(api, target: str, count: int = 2) -> dict:
    """Cek perangkat: 'IP' → ping DARI router; 'IP:PORT' → buka koneksi TCP dari komputer monitor
    (untuk server Windows yang memblokir ping, mis. port Remote Desktop 3389)."""
    host, port = split_target(target)
    if port is None:
        return {"ip": host, "port": None, **_ping(api, host, count)}
    import socket
    t0 = time.time()
    try:
        with socket.create_connection((host, port), timeout=3):
            ms = round((time.time() - t0) * 1000, 1)
        return {"ip": host, "port": port, "sent": 1, "received": 1, "loss_pct": 0.0, "avg_ms": ms}
    except OSError:
        return {"ip": host, "port": port, "sent": 1, "received": 0, "loss_pct": 100.0, "avg_ms": None}


def collect(api) -> dict:
    """Kumpulkan snapshot. `api` = objek librouteros.Api (atau tiruan saat tes)."""
    snap: dict[str, Any] = {"ts": time.time(), "time": datetime.now().isoformat(timespec="seconds"), "errors": {}}

    def section(name: str, fn):
        try:
            snap[name] = fn()
        except Exception as e:  # satu bagian gagal → catat, lanjut
            snap["errors"][name] = f"{type(e).__name__}: {e}"[:200]

    def identity():
        rows = _rows(api, "system", "identity")
        return rows[0].get("name") if rows else None

    def resource():
        r = _rows(api, "system", "resource")[0]
        total_mem = _num(r.get("total-memory")) or 0
        free_mem = _num(r.get("free-memory")) or 0
        total_hdd = _num(r.get("total-hdd-space")) or 0
        free_hdd = _num(r.get("free-hdd-space")) or 0
        return {
            "cpu_load": _num(r.get("cpu-load")),
            "mem_free_pct": round(free_mem / total_mem * 100, 1) if total_mem else None,
            "mem_total_mb": round(total_mem / 1048576, 1) if total_mem else None,
            "disk_free_pct": round(free_hdd / total_hdd * 100, 1) if total_hdd else None,
            "uptime_sec": parse_duration(r.get("uptime")),
            "uptime": r.get("uptime"),
            "version": r.get("version"),
            "board": r.get("board-name"),
        }

    def health():
        out: dict[str, float] = {}
        for row in _rows(api, "system", "health"):
            if "name" in row:  # RouterOS v7: satu baris per sensor
                v = _num(row.get("value"))
                if v is not None:
                    out[str(row["name"])] = v
            else:              # RouterOS v6: satu baris berisi semua sensor
                for k, v in row.items():
                    n = _num(v)
                    if n is not None and not k.startswith("."):
                        out[k] = n
        return out

    def interfaces():
        out = []
        for r in _rows(api, "interface"):
            out.append({
                "name": r.get("name"),
                "type": r.get("type"),
                "running": _bool(r.get("running")),
                "disabled": _bool(r.get("disabled")),
                "rx_byte": _num(r.get("rx-byte")),
                "tx_byte": _num(r.get("tx-byte")),
                "comment": r.get("comment"),
            })
        return out

    def ping():
        return {t: _ping(api, t) for t in config.PING_TARGETS}

    def netwatch():
        return [{"host": r.get("host"), "status": r.get("status"), "comment": r.get("comment"),
                 "disabled": _bool(r.get("disabled"))}
                for r in _rows(api, "tool", "netwatch")]

    def default_routes():
        out = []
        for r in _rows(api, "ip", "route"):
            if r.get("dst-address") == "0.0.0.0/0":
                out.append({"gateway": r.get("gateway"), "active": _bool(r.get("active")),
                            "disabled": _bool(r.get("disabled")), "distance": _num(r.get("distance")),
                            "comment": r.get("comment")})
        return out

    def devices():
        return {name: probe(api, target, 2) for name, target in config.DEVICES.items()}

    def dhcp_leases():
        rows = _rows(api, "ip", "dhcp-server", "lease")
        macs = {}
        for r in rows:
            mac = str(r.get("active-mac-address") or r.get("mac-address") or "").upper()
            if mac:
                macs[mac] = {"ip": r.get("active-address") or r.get("address"),
                             "name": r.get("comment") or r.get("host-name") or "", "status": r.get("status")}
        return {"total": len(rows), "bound": sum(1 for r in rows if r.get("status") == "bound"), "macs": macs}

    def login_logs():
        entries = []
        for r in _rows(api, "log"):
            msg = str(r.get("message", ""))
            entries.append({"id": _ros_id(r.get(".id")), "time": r.get("time"),
                            "topics": r.get("topics"), "message": msg})
        max_id = max((e["id"] for e in entries), default=-1)
        fails = [e for e in entries if "login failure" in e["message"].lower()]
        changes = [e for e in entries if _CHANGE_RE.search(e["message"])]
        return {"max_id": max_id, "fails": fails, "changes": changes}

    section("identity", identity)
    section("resource", resource)
    section("health", health)
    section("interfaces", interfaces)
    section("ping", ping)
    section("netwatch", netwatch)
    section("default_routes", default_routes)
    section("dhcp", dhcp_leases)
    if config.DEVICES:
        section("devices", devices)
    section("logs", login_logs)
    return snap


# ═══════════════════════════════════════════════════════════════════════════
#  Pemakaian bandwidth per perangkat (dari tabel koneksi /ip/firewall/connection)
#  orig-bytes = upload dari perangkat, repl-bytes = download ke perangkat.
# ═══════════════════════════════════════════════════════════════════════════
_CONN_FIELDS = (".id", "src-address", "dst-address", "orig-bytes", "repl-bytes")


def _select(api, path: tuple, fields: tuple) -> list[dict]:
    """print dengan .proplist (hemat CPU router); fallback ke print biasa."""
    p = api.path(*path)
    sel = getattr(p, "select", None)
    rows = sel(*fields) if callable(sel) else p
    return [dict(r) for r in rows]


def _ip_only(addr: Any) -> str:
    s = str(addr or "")
    return s.rsplit(":", 1)[0] if s.count(":") == 1 else s


def _is_private(ip: str) -> bool:
    try:
        return ipaddress.ip_address(ip).is_private
    except ValueError:
        return False


def device_names(api) -> dict[str, dict]:
    """IP → {name, mac} dari DHCP lease (comment > host-name > MAC) + IP router sendiri."""
    out: dict[str, dict] = {}
    try:
        for r in _rows(api, "ip", "dhcp-server", "lease"):
            ip = r.get("active-address") or r.get("address")
            if not ip:
                continue
            comment, host = r.get("comment"), r.get("host-name")
            if comment and host and str(host).lower() not in str(comment).lower():
                name = f"{comment} / {host}"  # nama dari admin + nama PC/HP-nya
            else:
                name = comment or host or r.get("active-mac-address") or r.get("mac-address")
            out[str(ip)] = {"name": str(name or ip), "mac": r.get("active-mac-address") or r.get("mac-address"),
                            "host": host, "status": r.get("status")}
    except Exception:
        pass
    try:
        for r in _rows(api, "ip", "address"):
            ip = str(r.get("address", "")).split("/")[0]
            if ip:
                out[ip] = {"name": f"Router sendiri ({r.get('interface')})", "mac": None}
    except Exception:
        pass
    return out


def conn_sample(api) -> dict[str, list]:
    """Koneksi perangkat LAN → internet: {conn_id: [ip, orig_bytes, repl_bytes]}."""
    out: dict[str, list] = {}
    for r in _select(api, ("ip", "firewall", "connection"), _CONN_FIELDS):
        src, dst = _ip_only(r.get("src-address")), _ip_only(r.get("dst-address"))
        if not _is_private(src) or _is_private(dst):
            continue
        out[str(r.get(".id"))] = [src, _num(r.get("orig-bytes")) or 0, _num(r.get("repl-bytes")) or 0]
    return out


def usage_delta(prev: dict | None, cur: dict) -> dict[str, list]:
    """Selisih byte per IP antara dua sampel: {ip: [download, upload]}.
    Koneksi baru dihitung penuh; koneksi yang counternya turun (id dipakai ulang) diabaikan."""
    out: dict[str, list] = {}
    for cid, (ip, orig, repl) in cur.items():
        old = (prev or {}).get(cid)
        if old and old[0] == ip:
            d_up, d_down = orig - old[1], repl - old[2]
            if d_up < 0 or d_down < 0:
                continue
        elif prev is None:
            continue  # sampel pertama hanya jadi patokan
        else:
            d_up, d_down = orig, repl
        acc = out.setdefault(ip, [0.0, 0.0])
        acc[0] += d_down
        acc[1] += d_up
    return out


def top_devices(api, seconds: float = 5, limit: int = 10) -> list[dict]:
    """Ukur pemakaian bandwidth per perangkat selama `seconds` detik (real-time)."""
    seconds = max(2.0, min(float(seconds), 30.0))
    first = conn_sample(api)
    t0 = time.time()
    time.sleep(seconds)
    second = conn_sample(api)
    dt = max(0.5, time.time() - t0)
    names = device_names(api)
    rows = []
    for ip, (down, up) in usage_delta(first, second).items():
        if down + up <= 0:
            continue
        info = names.get(ip, {})
        rows.append({"ip": ip, "name": info.get("name", ip), "mac": info.get("mac"),
                     "down_bps": round(down * 8 / dt), "up_bps": round(up * 8 / dt)})
    rows.sort(key=lambda r: -(r["down_bps"] + r["up_bps"]))
    return rows[:limit]


def interface_rates(api, seconds: float = 3) -> dict[str, dict]:
    """Laju trafik per interface (bps) dari selisih counter selama `seconds` detik."""
    seconds = max(1.0, min(float(seconds), 15.0))
    a = {r.get("name"): r for r in _rows(api, "interface")}
    t0 = time.time()
    time.sleep(seconds)
    b = {r.get("name"): r for r in _rows(api, "interface")}
    dt = max(0.5, time.time() - t0)
    out = {}
    for name, rb in b.items():
        ra = a.get(name)
        if not ra or _bool(rb.get("disabled")):
            continue
        rx0, tx0 = _num(ra.get("rx-byte")) or 0, _num(ra.get("tx-byte")) or 0
        rx1, tx1 = _num(rb.get("rx-byte")) or 0, _num(rb.get("tx-byte")) or 0
        if rx1 < rx0 or tx1 < tx0:
            continue
        out[str(name)] = {"rx_bps": round((rx1 - rx0) * 8 / dt), "tx_bps": round((tx1 - tx0) * 8 / dt),
                          "running": _bool(rb.get("running")), "comment": rb.get("comment")}
    return out


def recent_logs(api, keyword: str = "", limit: int = 30) -> list[dict]:
    rows = _rows(api, "log")
    if keyword:
        k = keyword.lower()
        rows = [r for r in rows if k in str(r.get("message", "")).lower() or k in str(r.get("topics", "")).lower()]
    return [{"time": r.get("time"), "topics": r.get("topics"), "message": r.get("message")}
            for r in rows[-max(1, min(int(limit), 100)):]]


def find_devices(api, keyword: str) -> list[dict]:
    """Cari perangkat di DHCP lease berdasarkan nama / IP / MAC."""
    k = (keyword or "").lower().strip()
    out = []
    for r in _rows(api, "ip", "dhcp-server", "lease"):
        hay = " ".join(str(r.get(f, "")) for f in ("address", "active-address", "mac-address", "host-name", "comment")).lower()
        if not k or k in hay:
            out.append({"ip": r.get("active-address") or r.get("address"), "mac": r.get("mac-address"),
                        "host_name": r.get("host-name"), "comment": r.get("comment"), "status": r.get("status"),
                        "last_seen": r.get("last-seen")})
    return out[:30]
