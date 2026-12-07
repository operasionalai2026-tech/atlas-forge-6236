"""Ambil snapshot kondisi router lewat RouterOS API (port 8728 / 8729).

Hanya perintah BACA (print) + /ping. Tidak ada perintah yang mengubah
konfigurasi router, jadi aman dipakai dengan user grup read-only.
Tiap bagian dibungkus try/except: satu bagian gagal (mis. /system/health
tidak ada di CHR) tidak menggagalkan seluruh snapshot.
"""
from __future__ import annotations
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


def connect():
    """Buka koneksi API. Import di dalam fungsi supaya modul lain (tes) tak butuh librouteros."""
    from librouteros import connect as ros_connect
    from librouteros.login import plain, token

    kwargs: dict[str, Any] = {
        "username": config.USER,
        "password": config.PASSWORD,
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


def _ping(api, target: str) -> dict:
    replies = list(api("/ping", address=target, count=config.PING_COUNT))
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

    def dhcp_leases():
        rows = _rows(api, "ip", "dhcp-server", "lease")
        return {"total": len(rows), "bound": sum(1 for r in rows if r.get("status") == "bound")}

    def login_logs():
        entries = []
        for r in _rows(api, "log"):
            msg = str(r.get("message", ""))
            entries.append({"id": _ros_id(r.get(".id")), "time": r.get("time"),
                            "topics": r.get("topics"), "message": msg})
        max_id = max((e["id"] for e in entries), default=-1)
        fails = [e for e in entries if "login failure" in e["message"].lower()]
        return {"max_id": max_id, "fails": fails}

    section("identity", identity)
    section("resource", resource)
    section("health", health)
    section("interfaces", interfaces)
    section("ping", ping)
    section("netwatch", netwatch)
    section("default_routes", default_routes)
    section("dhcp", dhcp_leases)
    section("logs", login_logs)
    return snap
