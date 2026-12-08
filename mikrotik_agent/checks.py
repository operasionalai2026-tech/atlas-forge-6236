"""Aturan deteksi masalah dari snapshot router.

evaluate(snap, state) → (issues, metrics)
  issues : {key: {"severity", "msg", "event"}}
           - severity: "kritis" | "peringatan" | "info"
           - event=True → kejadian sekali (reboot, serangan login): langsung
             dikirim, tanpa konfirmasi & tanpa pesan "pulih".
  metrics: angka turunan (laju trafik per interface, dsb) untuk laporan & AI.

`state` dimutasi untuk baseline: interface yang pernah up, counter trafik
sebelumnya, id log terakhir, uptime terakhir.
"""
from __future__ import annotations
import time
from datetime import datetime
import re

from . import config

_IP_RE = re.compile(r"from ([0-9a-fA-F:.]+)")


def _issue(issues: dict, key: str, severity: str, msg: str, event: bool = False) -> None:
    issues[key] = {"severity": severity, "msg": msg, "event": event}


def _fmt_rate(bps: float) -> str:
    if bps >= 1e9:
        return f"{bps / 1e9:.2f} Gbps"
    if bps >= 1e6:
        return f"{bps / 1e6:.1f} Mbps"
    return f"{bps / 1e3:.0f} kbps"


def evaluate(snap: dict, state: dict) -> tuple[dict, dict]:
    issues: dict = {}
    metrics: dict = {"rates": {}}
    errors = snap.get("errors", {})

    # ── Koneksi API ke router ─────────────────────────────────────────────
    if snap.get("unreachable"):
        # baseline trafik dibuang: selisih counter melintasi gangguan tidak akurat
        state.pop("counters_ts", None)
        _issue(issues, "router_unreachable", "kritis",
               f"Router tidak bisa dihubungi lewat API ({snap['unreachable']}). "
               "Bisa jadi router mati, hang, kabel LAN ke PC monitor putus, atau service API dimatikan.")
        return issues, metrics

    # ── Resource ──────────────────────────────────────────────────────────
    res = snap.get("resource") or {}
    cpu = res.get("cpu_load")
    if cpu is not None and cpu >= config.CPU_PCT:
        _issue(issues, "cpu_high", "peringatan", f"CPU tinggi: {cpu:.0f}% (ambang {config.CPU_PCT}%).")
    mem = res.get("mem_free_pct")
    if mem is not None and mem <= config.MEM_FREE_PCT:
        _issue(issues, "mem_low", "peringatan", f"RAM hampir habis: sisa {mem:.0f}% (ambang {config.MEM_FREE_PCT}%).")
    disk = res.get("disk_free_pct")
    if disk is not None and disk <= config.DISK_FREE_PCT:
        _issue(issues, "disk_low", "peringatan", f"Storage router hampir penuh: sisa {disk:.0f}%.")

    # Reboot: uptime turun dibanding polling sebelumnya
    up = res.get("uptime_sec")
    prev_up = state.get("uptime_sec")
    if up is not None and prev_up is not None and up + 5 < prev_up:
        _issue(issues, "rebooted", "info",
               f"Router baru saja RESTART (uptime sekarang {res.get('uptime')}). "
               "Cek listrik/UPS atau log sebelum reboot.", event=True)
    if up is not None:
        state["uptime_sec"] = up

    # ── Suhu ──────────────────────────────────────────────────────────────
    for name, val in (snap.get("health") or {}).items():
        if "temp" in name.lower() and val >= config.TEMP_C:
            _issue(issues, f"temp:{name}", "peringatan", f"Suhu {name} tinggi: {val:.0f}°C (ambang {config.TEMP_C}°C).")

    # ── Interface ─────────────────────────────────────────────────────────
    ifaces = snap.get("interfaces")
    if ifaces is not None:
        known_up = set(state.get("known_up", []))
        watch = set(config.WATCH_INTERFACES)
        ignore = set(config.IGNORE_INTERFACES)
        prev_ctr = state.get("counters", {})
        prev_ts = state.get("counters_ts")
        dt = (snap["ts"] - prev_ts) if prev_ts is not None else None
        metrics["dt"] = dt
        new_ctr = {}
        for it in ifaces:
            name = it["name"]
            if not name or name in ignore:
                continue
            if it["disabled"]:
                known_up.discard(name)  # dimatikan admin → bukan gangguan
                continue
            if it["running"]:
                known_up.add(name)
            elif name in watch or (not watch and name in known_up):
                label = f"{name} ({it['comment']})" if it.get("comment") else name
                sev = "kritis" if (name in watch or name in config.WAN_CAPACITY) else "peringatan"
                _issue(issues, f"iface_down:{name}", sev, f"Interface {label} DOWN (sebelumnya up).")

            # laju trafik dari selisih counter
            rx, tx = it.get("rx_byte"), it.get("tx_byte")
            if rx is not None and tx is not None:
                new_ctr[name] = [rx, tx]
                old = prev_ctr.get(name)
                if old and dt and dt > 0 and rx >= old[0] and tx >= old[1]:
                    rx_bps = (rx - old[0]) * 8 / dt
                    tx_bps = (tx - old[1]) * 8 / dt
                    metrics["rates"][name] = {"rx_bps": round(rx_bps), "tx_bps": round(tx_bps)}
                    cap = config.WAN_CAPACITY.get(name)
                    if cap:
                        peak = max(rx_bps, tx_bps)
                        util = peak / (cap * 1e6) * 100
                        if util >= config.WAN_UTIL_PCT:
                            _issue(issues, f"wan_util:{name}", "peringatan",
                                   f"Bandwidth {name} penuh: {_fmt_rate(peak)} ≈ {util:.0f}% dari {cap:g} Mbps.")
        if not watch:
            state["known_up"] = sorted(known_up)
        else:
            state["known_up"] = sorted(known_up | watch)
        state["counters"] = new_ctr
        state["counters_ts"] = snap["ts"]

    # ── Ping WAN ──────────────────────────────────────────────────────────
    pings = snap.get("ping")
    if pings:
        all_dead = all(p["loss_pct"] >= 100 for p in pings.values())
        if all_dead:
            _issue(issues, "internet_down", "kritis",
                   "INTERNET PUTUS: semua target ping (" + ", ".join(pings) + ") tidak membalas dari router.")
        else:
            for tgt, p in pings.items():
                if p["loss_pct"] >= config.PING_LOSS_PCT:
                    _issue(issues, f"ping_loss:{tgt}", "peringatan",
                           f"Packet loss ke {tgt}: {p['loss_pct']:.0f}% ({p['received']}/{p['sent']} balas).")
                elif p.get("avg_ms") is not None and p["avg_ms"] >= config.PING_RTT_MS:
                    _issue(issues, f"ping_rtt:{tgt}", "peringatan",
                           f"Latensi tinggi ke {tgt}: rata-rata {p['avg_ms']:.0f} ms (ambang {config.PING_RTT_MS} ms).")

    # ── Netwatch ──────────────────────────────────────────────────────────
    for nw in snap.get("netwatch") or []:
        if not nw.get("disabled") and str(nw.get("status")).lower() == "down":
            label = f"{nw['host']} ({nw['comment']})" if nw.get("comment") else nw["host"]
            _issue(issues, f"netwatch:{nw['host']}", "peringatan", f"Netwatch: host {label} DOWN.")

    # ── Perangkat yang dipantau (AP, switch, server) ─────────────────────
    for name, d in (snap.get("devices") or {}).items():
        if d.get("sent") and not d.get("received"):
            if d.get("port"):
                why = (f"port {d['port']} tidak bisa dihubungi dari komputer monitor. "
                       "Cek server menyala, kabel LAN, dan layanannya (mis. Remote Desktop).")
            else:
                why = "tidak membalas ping dari router. Cek listrik/adaptor dan kabel LAN-nya."
            _issue(issues, f"device_down:{name}", "kritis", f"Perangkat {name} ({d.get('ip')}) MATI: {why}")

    # ── Default route ─────────────────────────────────────────────────────
    routes = snap.get("default_routes")
    if config.CHECK_DEFAULT_ROUTE and routes is not None and routes:
        enabled = [r for r in routes if not r["disabled"]]
        if enabled and not any(r["active"] for r in enabled):
            _issue(issues, "no_default_route", "kritis",
                   "Tidak ada default route (0.0.0.0/0) yang aktif — gateway ISP tidak terjangkau.")
        else:
            # failover: route utama (distance terkecil) tidak aktif tapi cadangan aktif
            by_dist = sorted(enabled, key=lambda r: r["distance"] if r["distance"] is not None else 99)
            if len(by_dist) > 1 and not by_dist[0]["active"] and any(r["active"] for r in by_dist[1:]):
                gw = by_dist[0]["gateway"]
                _issue(issues, "failover_active", "peringatan",
                       f"Jalur utama (gateway {gw}) tidak aktif — trafik sedang lewat jalur CADANGAN.")

    # ── Login gagal (brute force) ─────────────────────────────────────────
    logs = snap.get("logs")
    if logs is not None:
        last_id = state.get("log_max_id", -1)
        if logs["max_id"] < last_id:  # buffer log ter-reset (reboot)
            last_id = -1
        fresh = [e for e in logs["fails"] if e["id"] > last_id] if last_id >= 0 else []
        state["log_max_id"] = logs["max_id"]
        if config.CONFIG_CHANGE_ALERT and last_id >= 0:
            changed = [e for e in logs.get("changes", []) if e["id"] > last_id
                       and config.BW_USER not in e["message"]]  # perubahan oleh bot #bw sudah dilaporkan sendiri
            if changed:
                lines = "; ".join(f"{e.get('time')} {e['message'][:160]}" for e in changed[-5:])
                more = f" (+{len(changed) - 5} lainnya)" if len(changed) > 5 else ""
                _issue(issues, "config_changed", "peringatan",
                       f"⚙️ Pengaturan router DIUBAH: {lines}{more}", event=True)
        if len(fresh) >= config.LOGIN_FAIL_MAX:
            ips: dict[str, int] = {}
            for e in fresh:
                m = _IP_RE.search(e["message"])
                if m:
                    ips[m.group(1)] = ips.get(m.group(1), 0) + 1
            top = ", ".join(f"{ip} ({n}x)" for ip, n in sorted(ips.items(), key=lambda x: -x[1])[:5])
            _issue(issues, "login_fail_burst", "peringatan",
                   f"{len(fresh)} percobaan login GAGAL sejak polling terakhir"
                   + (f" dari: {top}" if top else "") + ". Kemungkinan brute force.", event=True)

    # ── Perangkat baru pertama kali masuk jaringan ───────────────────────
    macs = (snap.get("dhcp") or {}).get("macs")
    if macs is not None and config.NEW_DEVICE_ALERT:
        known = state.get("known_macs")
        if known is None:  # pertama kali: semua perangkat sekarang dianggap dikenal
            state["known_macs"] = {m: v.get("name") or "" for m, v in macs.items()}
        else:
            new = {m: v for m, v in macs.items() if m not in known}
            for m, v in new.items():
                known[m] = v.get("name") or ""
            if new:
                state.setdefault("new_devices", []).extend(
                    {"mac": m, "ip": v.get("ip"), "name": v.get("name"),
                     "time": datetime.fromtimestamp(snap.get("ts") or time.time()).isoformat(timespec="minutes")}
                    for m, v in new.items())
                del state["new_devices"][:-100]
                if len(new) > 10:  # mis. setelah state dihapus: ringkas saja
                    _issue(issues, "new_device", "info", f"{len(new)} perangkat baru tercatat di DHCP.", event=True)
                else:
                    desc = "; ".join(f"{v.get('name') or 'tanpa nama'} ({v.get('ip')}, MAC {m})" for m, v in new.items())
                    _issue(issues, "new_device", "peringatan",
                           f"📱 Perangkat BARU masuk jaringan: {desc}. Kalau tidak dikenal, cek siapa pemiliknya "
                           "(mungkin password WiFi bocor).", event=True)

    # Bagian yang gagal dibaca (bukan masalah jaringan, tapi perlu tahu)
    important = {k: v for k, v in errors.items() if k in ("resource", "interfaces", "ping")}
    if important:
        _issue(issues, "collect_error", "info",
               "Sebagian data gagal dibaca: " + "; ".join(f"{k}: {v}" for k, v in important.items()))

    return issues, metrics
