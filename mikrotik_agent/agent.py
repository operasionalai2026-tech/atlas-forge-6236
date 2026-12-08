"""Orkestrasi: polling → evaluasi → state (baru/pulih/pengingat) → AI → WhatsApp."""
from __future__ import annotations
import copy
import json
import logging
import os
import sys
import time
from datetime import datetime, timedelta

from . import ai, checks, config, routeros

log = logging.getLogger("mikrotik_agent")

SEV_ICON = {"kritis": "🔴", "peringatan": "🟠", "info": "🔵"}
HISTORY_MAX = 300
OUTBOX_MAX = 20


# ── logging ─────────────────────────────────────────────────────────────────
def setup_logging() -> None:
    if log.handlers:
        return
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
        except Exception:
            pass
    os.makedirs(config.LOG_DIR, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s [%(levelname)-7s] %(message)s", datefmt="%H:%M:%S")
    fh = logging.FileHandler(os.path.join(config.LOG_DIR, f"mikrotik_{datetime.now():%Y-%m-%d}.log"), encoding="utf-8")
    fh.setFormatter(fmt)
    ch = logging.StreamHandler()
    ch.setFormatter(fmt)
    log.setLevel(logging.INFO)
    log.addHandler(fh)
    log.addHandler(ch)
    log.propagate = False


# ── state ───────────────────────────────────────────────────────────────────
def load_state() -> dict:
    try:
        with open(config.STATE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}
    except (json.JSONDecodeError, OSError) as e:
        log.warning(f"State rusak ({e}) — mulai dari awal.")
        return {}


def save_state(state: dict) -> None:
    os.makedirs(os.path.dirname(config.STATE_FILE) or ".", exist_ok=True)
    tmp = config.STATE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1, default=str)
    os.replace(tmp, config.STATE_FILE)


# ── kirim WhatsApp (daemon lokal → Fonnte, tanpa Node.js) ───────────────────
def _send(message: str, dry_run: bool, group: bool = False) -> bool:
    if dry_run:
        tag = "[GRUP] " if group else ""
        print("\n" + "─" * 60 + "\n" + tag + message + "\n" + "─" * 60)
        return True
    if group:
        from .notify import send_group
        return send_group(message, config.ALERT_GROUP)
    from .notify import send_whatsapp
    return send_whatsapp(message)


def deliver(state: dict, message: str | None, dry_run: bool, group: bool = False) -> None:
    """Kirim pesan; kalau gagal (mis. internet putus) simpan di outbox & coba lagi nanti."""
    if group and not config.ALERT_GROUP:
        return
    outbox = state.setdefault("outbox_group" if group else "outbox", [])
    while outbox:
        if not _send(outbox[0], dry_run, group):
            break
        outbox.pop(0)
    if not message:
        return
    if outbox or not _send(message, dry_run, group):
        stamp = datetime.now().strftime("%d/%m %H:%M")
        outbox.append(f"(tertunda, dibuat {stamp})\n{message}")
        del outbox[:-OUTBOX_MAX]
        log.warning(f"Pesan {'grup ' if group else ''}belum terkirim — disimpan di antrean ({len(outbox)}).")


def _group_wants(severity: str) -> bool:
    """Apakah gangguan dengan tingkat ini ikut dikabarkan ke grup WhatsApp?"""
    if not config.ALERT_GROUP:
        return False
    if config.ALERT_GROUP_LEVEL == "semua":
        return severity in ("kritis", "peringatan")
    return severity == "kritis"


def group_message(label: str, alerts: dict, recovered: dict, now: float) -> str | None:
    """Pesan singkat untuk grup: hanya gangguan yang relevan dan kabar pulihnya."""
    parts = []
    down = [v for v in alerts.values() if _group_wants(v["severity"])]
    if down:
        lines = [f"🔴 *Info gangguan jaringan — {label}*"]
        lines += [f"{SEV_ICON.get(v['severity'], '•')} {v['msg']}" for v in down]
        lines += ["", "Sedang dicek. Info berikutnya dikirim saat sudah normal."]
        parts.append("\n".join(lines))
    up = [a for a in recovered.values() if _group_wants(a["severity"])]
    if up:
        lines = [f"✅ *Jaringan normal kembali — {label}*"]
        lines += [f"• {a['msg']} (gangguan {_dur(now - a['since'])})" for a in up]
        parts.append("\n".join(lines))
    return "\n\n".join(parts) if parts else None


# ── helpers ─────────────────────────────────────────────────────────────────
def router_label(snap: dict) -> str:
    return config.ROUTER_NAME or snap.get("identity") or config.HOST


def _dur(sec: float) -> str:
    sec = int(sec)
    if sec < 3600:
        return f"{max(1, sec // 60)} menit"
    h, m = divmod(sec // 60, 60)
    return f"{h} jam {m} menit" if h < 24 else f"{h // 24} hari {h % 24} jam"


# sampel tabel koneksi sebelumnya (di memori proses --loop) untuk hitung pemakaian per perangkat
_USAGE: dict = {"prev": None, "ts": 0.0}


def fmt_rate(bps: float) -> str:
    return checks._fmt_rate(bps)


def fmt_bytes(b: float) -> str:
    return f"{b / 1e9:.2f} GB" if b >= 1e9 else f"{b / 1e6:.0f} MB"


def _usage_due(now: float) -> bool:
    return config.TOP_INTERVAL_MIN > 0 and now - _USAGE["ts"] >= config.TOP_INTERVAL_MIN * 60 - 5


def with_router(fn):
    """Buka koneksi API, jalankan fn(api), tutup lagi."""
    api = routeros.connect()
    try:
        return fn(api)
    finally:
        try:
            api.close()
        except Exception:
            pass


def take_snapshot(with_usage: bool = False) -> dict:
    try:
        api = routeros.connect()
    except Exception as e:
        return {"ts": time.time(), "time": datetime.now().isoformat(timespec="seconds"),
                "errors": {}, "unreachable": f"{type(e).__name__}: {e}"[:200]}
    try:
        snap = routeros.collect(api)
        if with_usage:
            try:
                snap["conn_sample"] = routeros.conn_sample(api)
                snap["device_names"] = routeros.device_names(api)
            except Exception as e:
                snap["errors"]["connections"] = f"{type(e).__name__}: {e}"[:200]
        return snap
    finally:
        try:
            api.close()
        except Exception:
            pass


def _daily(state: dict, ts: float) -> dict:
    d = state.setdefault("daily", {"since": ts, "samples": 0, "cpu_sum": 0.0, "cpu_max": 0.0,
                                   "rtt_sum": 0.0, "rtt_n": 0, "loss_max": 0.0, "bytes": {},
                                   "unreachable_polls": 0})
    d.setdefault("devices", {})
    return d


def _accumulate_usage(state: dict, snap: dict) -> None:
    cur = snap.get("conn_sample")
    if cur is None:
        return
    delta = routeros.usage_delta(_USAGE["prev"], cur)
    _USAGE.update(prev=cur, ts=snap["ts"])
    names = snap.get("device_names") or {}
    hourly = state.setdefault("hourly", {"since": snap["ts"], "devices": {}})
    for devs in (_daily(state, snap["ts"])["devices"], hourly["devices"]):
        for ip, (down, up) in delta.items():
            acc = devs.setdefault(ip, [0.0, 0.0, None])
            acc[0] += down
            acc[1] += up
            if names.get(ip):
                acc[2] = names[ip]["name"]


def measure_top(seconds: float = 5, limit: int = 5) -> list[dict]:
    try:
        return with_router(lambda api: routeros.top_devices(api, seconds, limit))
    except Exception as e:
        log.warning(f"Gagal mengukur pemakai bandwidth: {e}")
        return []


def format_top(rows: list[dict]) -> list[str]:
    return [f"{i}. {r['name']} ({r['ip']}) ↓{fmt_rate(r['down_bps'])} ↑{fmt_rate(r['up_bps'])}"
            for i, r in enumerate(rows, 1)]


def _accumulate_daily(state: dict, snap: dict, metrics: dict) -> None:
    d = _daily(state, snap["ts"])
    d["samples"] += 1
    if snap.get("unreachable"):
        d["unreachable_polls"] += 1
        return
    cpu = (snap.get("resource") or {}).get("cpu_load")
    if cpu is not None:
        d["cpu_sum"] += cpu
        d["cpu_max"] = max(d["cpu_max"], cpu)
    for p in (snap.get("ping") or {}).values():
        if p.get("avg_ms") is not None:
            d["rtt_sum"] += p["avg_ms"]
            d["rtt_n"] += 1
        d["loss_max"] = max(d["loss_max"], p.get("loss_pct") or 0)
    dt = metrics.get("dt") or 0
    for name, r in metrics.get("rates", {}).items():
        b = d["bytes"].setdefault(name, [0, 0])
        b[0] += r["rx_bps"] * dt / 8
        b[1] += r["tx_bps"] * dt / 8


# ── kuota harian, tawaran pembatasan, rekap bulanan ─────────────────────────
def _check_quota(state: dict, issues: dict) -> list[str]:
    """Perangkat yang baru melewati MIKROTIK_QUOTA_GB hari ini → event (1x per perangkat per periode)."""
    if config.QUOTA_GB <= 0:
        return []
    d = state.get("daily") or {}
    period = str(d.get("since"))
    alerted = state.setdefault("quota_alerted", {})
    hits = []
    for ip, (down, up, name) in (d.get("devices") or {}).items():
        if down + up >= config.QUOTA_GB * 1e9 and alerted.get(ip) != period:
            alerted[ip] = period
            hits.append(ip)
            _issue_event(issues, f"quota:{ip}", "peringatan",
                         f"📦 {name or ip} ({ip}) sudah memakai {fmt_bytes(down + up)} hari ini "
                         f"(batas wajar {config.QUOTA_GB:g} GB).")
    for ip in [k for k, v in alerted.items() if v != period]:
        del alerted[ip]
    return hits


def _issue_event(issues: dict, key: str, severity: str, msg: str) -> None:
    issues[key] = {"severity": severity, "msg": msg, "event": True}


def _make_offers(state: dict, quota_ips: list[str], new: dict, metrics: dict) -> list[str]:
    from . import bandwidth
    out = []
    devs = (state.get("daily") or {}).get("devices") or {}
    for ip in quota_ips:
        name = devs.get(ip, [0, 0, None])[2] or ip
        t = bandwidth.offer(ip, f"📦 {name} ({ip}) sudah memakai {fmt_bytes(sum(devs[ip][:2]))} hari ini.",
                            cooldown_min=12 * 60)
        if t:
            out.append(t)
    wans = [k.split(":", 1)[1] for k in new if k.startswith("wan_util:")]
    top = metrics.get("top_devices") or []
    if wans and top:
        cap = sum(config.WAN_CAPACITY.get(w, 0) for w in wans) * 1e6
        first = top[0]
        share = max(first["down_bps"], first["up_bps"]) / cap * 100 if cap else 0
        if share >= config.BW_OFFER_SHARE_PCT:
            t = bandwidth.offer(first["ip"], f"🌐 Bandwidth {', '.join(wans)} penuh. {first['name']} ({first['ip']}) "
                                             f"memakai {share:.0f}% kapasitas ({fmt_rate(first['down_bps'])}).")
            if t:
                out.append(t)
    return out


def _send_offers(state: dict, offers: list[str], dry_run: bool) -> None:
    for t in offers:
        if dry_run:
            print("\n[TAWARAN via bot] " + t)
            continue
        from .notify import send_dm_via_bot
        if not send_dm_via_bot(t, config.BW_ALLOWED):
            # bot WhatsApp tidak jalan → kirim lewat jalur biasa, balasan harus ke nomor bot
            deliver(state, t + "\n\n(Balas ke *nomor bot*, bukan ke nomor ini.)", dry_run)


def _month(state: dict, ts: float) -> dict:
    ym = datetime.fromtimestamp(ts).strftime("%Y-%m")
    months = state.setdefault("monthly", {})
    for old in sorted(months)[:-13]:
        del months[old]
    return months.setdefault(ym, {"polls": 0, "down_polls": 0, "unknown_polls": 0, "failover_polls": 0,
                                  "rtt_sum": 0.0, "rtt_n": 0, "outages": 0, "outage_min": 0, "longest_min": 0,
                                  "wan_bytes": 0.0, "interval": config.INTERVAL_SEC})


def _accumulate_month(state: dict, snap: dict, metrics: dict, current: dict, recovered: dict) -> None:
    mo = _month(state, snap["ts"])
    mo["polls"] += 1
    mo["interval"] = config.INTERVAL_SEC
    if snap.get("unreachable"):
        mo["unknown_polls"] += 1
    elif "internet_down" in current:
        mo["down_polls"] += 1
    if "failover_active" in current:
        mo["failover_polls"] += 1
    for p in (snap.get("ping") or {}).values():
        if p.get("avg_ms") is not None:
            mo["rtt_sum"] += p["avg_ms"]
            mo["rtt_n"] += 1
    dt = metrics.get("dt") or 0
    for name, r in (metrics.get("rates") or {}).items():
        if name in config.WAN_CAPACITY:
            mo["wan_bytes"] += (r["rx_bps"] + r["tx_bps"]) * dt / 8
    a = recovered.get("internet_down")
    if a:
        dur = round((snap["ts"] - a["since"]) / 60)
        mo["outages"] += 1
        mo["outage_min"] += dur
        mo["longest_min"] = max(mo["longest_min"], dur)


def monthly_message(ym: str, mo: dict, label: str, partial: bool = False) -> str:
    known = mo["polls"] - mo["unknown_polls"]
    up_pct = 100 * (1 - mo["down_polls"] / known) if known else None
    names = ["", "Januari", "Februari", "Maret", "April", "Mei", "Juni", "Juli", "Agustus", "September",
             "Oktober", "November", "Desember"]
    y, m = ym.split("-")
    lines = [f"📅 *Laporan ISP bulan {names[int(m)]} {y}{' (sejauh ini)' if partial else ''} — {label}*"]
    if up_pct is not None:
        icon = "✅" if up_pct >= 99.5 else "🟠" if up_pct >= 98 else "🔴"
        lines.append(f"{icon} Internet tersedia: *{up_pct:.2f}%* dari waktu terpantau")
    lines += [f"🔴 Internet putus: *{mo['outages']}x*, total ±{mo['outage_min']} menit"
              + (f", terlama {mo['longest_min']} menit" if mo["outages"] else "")]
    if mo["failover_polls"]:
        lines.append(f"🔀 Memakai jalur cadangan: ±{mo['failover_polls'] * mo.get('interval', 60) // 60} menit")
    if mo["rtt_n"]:
        lines.append(f"🌐 Ping rata-rata: {mo['rtt_sum'] / mo['rtt_n']:.0f} ms")
    if mo["wan_bytes"]:
        lines.append(f"📦 Total trafik internet: {fmt_bytes(mo['wan_bytes'])}")
    if mo["unknown_polls"]:
        lines.append(f"❔ Router/komputer monitor tidak terpantau: ±{mo['unknown_polls'] * mo.get('interval', 60) // 60} menit")
    lines.append("\nData ini bisa dipakai sebagai bukti saat komplain ke ISP.")
    return "\n".join(lines)


def monthly_due(state: dict, now: datetime | None = None) -> str | None:
    """Bulan lalu (YYYY-MM) yang laporannya belum dikirim, setelah tgl 1 jam MONTHLY_TIME."""
    if not config.MONTHLY_TIME:
        return None
    now = now or datetime.now()
    try:
        hh, mm = (int(x) for x in config.MONTHLY_TIME.split(":"))
    except ValueError:
        return None
    if now.day == 1 and (now.hour, now.minute) < (hh, mm):
        return None
    prev = (now.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
    if state.get("monthly_sent") == prev or prev not in (state.get("monthly") or {}):
        return None
    return prev


def send_monthly(state: dict, ym: str, dry_run: bool = False) -> str:
    message = monthly_message(ym, state["monthly"][ym], config.ROUTER_NAME or state.get("identity") or config.HOST)
    deliver(state, message, dry_run)
    state["monthly_sent"] = ym
    return message


# ── satu siklus polling ─────────────────────────────────────────────────────
def poll(state: dict, dry_run: bool = False, snap: dict | None = None) -> dict:
    snap = snap if snap is not None else take_snapshot(with_usage=_usage_due(time.time()))
    now = snap["ts"]
    issues, metrics = checks.evaluate(snap, state)
    _accumulate_usage(state, snap)
    quota_ips = _check_quota(state, issues)
    label = router_label(snap)
    if snap.get("identity"):
        state["identity"] = snap["identity"]

    events = {k: v for k, v in issues.items() if v["event"]}
    current = {k: v for k, v in issues.items() if not v["event"]}

    pending = state.setdefault("pending", {})
    active = state.setdefault("active", {})
    history = state.setdefault("history", [])

    # hitung kemunculan berturut-turut (anti false alarm sesaat)
    for k in list(pending):
        if k not in current:
            del pending[k]
    new: dict = {}
    for k, v in current.items():
        p = pending.setdefault(k, {"count": 0, "first": now})
        p["count"] += 1
        if k in active:
            active[k]["msg"] = v["msg"]  # perbarui angka terbaru
        elif p["count"] >= config.CONFIRM_POLLS:
            active[k] = {**v, "since": p["first"], "last_notified": now}
            new[k] = v

    # pulih: aktif tapi tidak terdeteksi lagi. Saat router tak terjangkau,
    # masalah lain tidak bisa dicek → jangan dianggap pulih.
    recovered = {}
    for k in list(active):
        if k in current:
            continue
        if snap.get("unreachable") and k != "router_unreachable":
            continue
        a = active.pop(k)
        recovered[k] = a
        history.append({"key": k, "severity": a["severity"], "msg": a["msg"],
                        "start": datetime.fromtimestamp(a["since"]).isoformat(timespec="minutes"),
                        "end": datetime.fromtimestamp(now).isoformat(timespec="minutes"),
                        "duration_min": round((now - a["since"]) / 60)})
    for k, v in events.items():
        history.append({"key": k, "severity": v["severity"], "msg": v["msg"],
                        "start": datetime.fromtimestamp(now).isoformat(timespec="minutes"),
                        "end": None, "duration_min": 0})
    del history[:-HISTORY_MAX]

    reminders = {}
    for k, a in active.items():
        if k not in new and now - a.get("last_notified", now) >= config.REMIND_MIN * 60:
            a["last_notified"] = now
            reminders[k] = a

    # ── susun pesan ──
    parts = []
    alerts = {**new, **events}
    if alerts:
        lines = [f"🚨 *Gangguan jaringan — {label}*"]
        lines += [f"{SEV_ICON.get(v['severity'], '•')} {v['msg']}" for v in alerts.values()]
        if any(k.startswith("wan_util:") for k in alerts):
            top = measure_top(5, 5)
            if top:
                metrics["top_devices"] = top
                lines += ["", "📊 *Pemakai bandwidth terbesar saat ini:*"] + format_top(top)
        skip_ai = "internet_down" in active or "router_unreachable" in active
        analysis = None if skip_ai else ai.diagnose(alerts, active, snap, metrics, history)
        if analysis:
            lines += ["", "🤖 *Analisis AI:*", analysis]
        parts.append("\n".join(lines))
    if recovered:
        lines = [f"✅ *Pulih — {label}*"]
        lines += [f"• {a['msg']} (berlangsung {_dur(now - a['since'])})" for a in recovered.values()]
        parts.append("\n".join(lines))
    if reminders:
        lines = [f"⏰ *Masih bermasalah — {label}*"]
        lines += [f"{SEV_ICON.get(a['severity'], '•')} {a['msg']} (sejak {_dur(now - a['since'])} lalu)"
                  for a in reminders.values()]
        parts.append("\n".join(lines))

    offers = _make_offers(state, quota_ips, new, metrics)
    if offers and parts:
        parts[0] += "\n\n💡 Saran pembatasan dikirim lewat chat pribadi dari nomor bot."
    message = "\n\n".join(parts) if parts else None
    deliver(state, message, dry_run)
    _send_offers(state, offers, dry_run)
    gmsg = group_message(label, alerts, recovered, now)
    deliver(state, gmsg, dry_run, group=True)
    _accumulate_daily(state, snap, metrics)
    _accumulate_month(state, snap, metrics, current, recovered)

    status = "OK" if not active else f"{len(active)} masalah aktif"
    log.info(f"[{label}] polling selesai — {status}; baru={len(new)} event={len(events)} "
             f"pulih={len(recovered)} pengingat={len(reminders)}")
    return {"issues": issues, "new": new, "events": events, "recovered": recovered,
            "reminders": reminders, "message": message, "group_message": gmsg, "metrics": metrics}


# ── laporan harian ──────────────────────────────────────────────────────────
def report(state: dict, dry_run: bool = False) -> str:
    snap = take_snapshot()
    now = snap["ts"]
    d = state.get("daily") or {}
    since = d.get("since", now)
    res = snap.get("resource") or {}
    label = router_label(snap)
    window_start = datetime.fromtimestamp(since).isoformat(timespec="minutes")
    incidents = [h for h in state.get("history", []) if h["start"] >= window_start]
    top_dev = sorted(d.get("devices", {}).items(), key=lambda x: -(x[1][0] + x[1][1]))[:5]
    top_if = sorted(((n, b[0] + b[1], b) for n, b in d.get("bytes", {}).items()),
                    key=lambda x: -x[1])[:5]

    summary = {
        "router": label,
        "periode": f"{window_start} s/d {datetime.fromtimestamp(now).isoformat(timespec='minutes')}",
        "routeros": res.get("version"), "board": res.get("board"), "uptime": res.get("uptime"),
        "jumlah_polling": d.get("samples", 0),
        "polling_router_tak_terjangkau": d.get("unreachable_polls", 0),
        "cpu_rata2": round(d["cpu_sum"] / max(1, d["samples"] - d.get("unreachable_polls", 0)), 1) if d.get("samples") else None,
        "cpu_maks": d.get("cpu_max"),
        "ping_rata2_ms": round(d["rtt_sum"] / d["rtt_n"], 1) if d.get("rtt_n") else None,
        "ping_loss_maks_pct": d.get("loss_max"),
        "trafik_teratas_GB": {n: {"download": round(b[0] / 1e9, 2), "upload": round(b[1] / 1e9, 2)} for n, _, b in top_if},
        "perangkat_teratas_GB_perkiraan": {
            (info[2] or ip): {"ip": ip, "download": round(info[0] / 1e9, 2), "upload": round(info[1] / 1e9, 2)}
            for ip, info in top_dev},
        "dhcp_clients": snap.get("dhcp"),
        "insiden": incidents,
        "masalah_masih_aktif": [a["msg"] for a in state.get("active", {}).values()],
    }

    lines = [f"📊 *Laporan harian jaringan — {label}*",
             f"Periode: {summary['periode'].replace('T', ' ')}"]
    if res:
        lines.append(f"RouterOS {res.get('version')} · uptime {res.get('uptime')}")
    if summary["cpu_rata2"] is not None:
        lines.append(f"CPU rata2 {summary['cpu_rata2']}% (maks {summary['cpu_maks']:.0f}%)")
    if summary["ping_rata2_ms"] is not None:
        lines.append(f"Ping rata2 {summary['ping_rata2_ms']} ms (loss maks {summary['ping_loss_maks_pct']:.0f}%)")
    for n, info in summary["trafik_teratas_GB"].items():
        lines.append(f"• {n}: ↓{info['download']} GB ↑{info['upload']} GB")
    if top_dev:
        lines.append("Perangkat paling boros (perkiraan):")
        lines += [f"{i}. {info[2] or ip} ({ip}): ↓{fmt_bytes(info[0])} ↑{fmt_bytes(info[1])}"
                  for i, (ip, info) in enumerate(top_dev, 1)]
    lines.append(f"Insiden: {len(incidents)} · masih aktif: {len(summary['masalah_masih_aktif'])}")
    narrative = ai.daily_report(summary)
    if narrative:
        lines += ["", "🤖 *Ringkasan AI:*", narrative]
    message = "\n".join(lines)
    deliver(state, message, dry_run)

    state.pop("daily", None)  # mulai periode baru
    state["last_report_date"] = datetime.now().strftime("%Y-%m-%d")
    return message


def _slots() -> list[tuple[int, int, str]]:
    out = set()
    for t in config.STATUS_TIMES:
        t = t.strip()
        try:
            if "-" in t:                       # rentang jam "08-21" → tiap jam tepat
                a, b = (int(x.split(":")[0]) for x in t.split("-", 1))
                out.update((h, 0) for h in range(a, b + 1) if 0 <= h < 24)
            else:
                hh, mm = (int(x) for x in t.split(":"))
                if 0 <= hh < 24 and 0 <= mm < 60:
                    out.add((hh, mm))
        except ValueError:
            continue
    return [(hh, mm, f"{hh:02d}:{mm:02d}") for hh, mm in sorted(out)]


def _due(sent: dict, slots, now: datetime) -> str | None:
    """Jadwal yang harus dikirim sekarang, 1x per hari. Lewat > 60 menit → dilewati
    (komputer yang baru menyala tidak mengirim banyak laporan sekaligus)."""
    today = now.strftime("%Y-%m-%d")
    due = None
    for hh, mm, label in slots:
        at = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if now < at or sent.get(label) == today:
            continue
        if (now - at).total_seconds() <= 3600:
            due = label
        else:
            sent[label] = today
    for label in [k for k in sent if k != due]:
        if sent[label] != today and label not in {s[2] for s in slots}:
            del sent[label]  # jadwal lama yang sudah dihapus dari pengaturan
    return due


def status_due(state: dict, now: datetime | None = None) -> str | None:
    return _due(state.setdefault("status_sent", {}), _slots(), now or datetime.now())


def closing_due(state: dict, now: datetime | None = None) -> str | None:
    try:
        hh, mm = (int(x) for x in (config.CLOSING_TIME or "").split(":"))
    except ValueError:
        return None
    return _due(state.setdefault("closing_sent", {}), [(hh, mm, f"{hh:02d}:{mm:02d}")], now or datetime.now())


def ranking(devices: dict, n: int | None = None) -> list[str]:
    """Peringkat pemakai terbanyak: '1. Nama — IP: total (↓ ↑)'."""
    rows = sorted(devices.items(), key=lambda x: -(x[1][0] + x[1][1]))
    rows = [(ip, v) for ip, v in rows if v[0] + v[1] >= 1e6][: n or config.TOP_N]
    medal = {1: "🥇", 2: "🥈", 3: "🥉"}
    return [f"{medal.get(i, f'{i}.')} {v[2] or '(tanpa nama)'} — {ip}: *{fmt_bytes(v[0] + v[1])}* "
            f"(↓{fmt_bytes(v[0])} ↑{fmt_bytes(v[1])})" for i, (ip, v) in enumerate(rows, 1)]


def _connected_line(snap: dict, used: int) -> str:
    dh = snap.get("dhcp") or {}
    return (f"📱 Perangkat terhubung sekarang: *{dh.get('bound', '-')}*"
            + (f" · memakai internet: {used}" if used else ""))


def status_message(state: dict, slot: str) -> str:
    snap = take_snapshot()
    label = router_label(snap)
    lines = [f"🕐 *Laporan jaringan jam {slot} — {label}*"]
    if snap.get("unreachable"):
        lines.append(f"🔴 Router tidak bisa dihubungi: {snap['unreachable']}")
        return "\n".join(lines)
    issues, _ = checks.evaluate(snap, copy.deepcopy(state))
    lines.append("✅ Jaringan normal." if not issues else f"⚠️ {len(issues)} hal perlu diperhatikan:")
    lines += [f"{SEV_ICON.get(v['severity'], '•')} {v['msg']}" for v in issues.values()]
    pings = [f"{t} {p['avg_ms']:.0f} ms" if p.get("avg_ms") is not None else f"{t} tidak membalas"
             for t, p in (snap.get("ping") or {}).items()]
    if pings:
        lines.append("🌐 Ping: " + ", ".join(pings))
    if snap.get("devices"):
        lines.append("📶 " + " · ".join(f"{n} {'✅' if d.get('received') else '🔴'}" for n, d in snap["devices"].items()))
    h = state.get("hourly") or {}
    hdev = h.get("devices") or {}
    lines += ["", _connected_line(snap, len([v for v in hdev.values() if v[0] + v[1] >= 1e6]))]
    since = f"sejak {datetime.fromtimestamp(h['since']).strftime('%H:%M')}" if h.get("since") else "1 jam terakhir"
    rank = ranking(hdev)
    lines += ["", f"🏆 *Peringkat pemakai terbanyak ({since}):*"] + (rank or ["Belum ada pemakaian tercatat."])
    d = (state.get("daily") or {}).get("devices") or {}
    if d:
        lines += ["", f"📦 Total hari ini (perkiraan): {fmt_bytes(sum(v[0] + v[1] for v in d.values()))}"]
    return "\n".join(lines)


def send_status(state: dict, slot: str, dry_run: bool = False) -> str:
    message = status_message(state, slot)
    deliver(state, message, dry_run)
    if config.STATUS_TO_GROUP:
        deliver(state, message, dry_run, group=True)
    state.setdefault("status_sent", {})[slot] = datetime.now().strftime("%Y-%m-%d")
    state["hourly"] = {"since": time.time(), "devices": {}}  # mulai hitungan jam berikutnya
    log.info(f"Laporan jam {slot} dikirim.")
    return message


def closing_message(state: dict) -> str:
    snap = take_snapshot()
    label = router_label(snap)
    now = datetime.now()
    d = state.get("daily") or {}
    since = datetime.fromtimestamp(d["since"]).strftime("%H:%M") if d.get("since") else "pagi"
    lines = [f"🏁 *Laporan tutup operasional — {label}*",
             f"📅 {now.strftime('%d/%m/%Y')} · periode {since}–{now.strftime('%H:%M')}"]
    if snap.get("unreachable"):
        lines.append(f"🔴 Router tidak bisa dihubungi saat laporan dibuat: {snap['unreachable']}")
    else:
        issues, _ = checks.evaluate(snap, copy.deepcopy(state))
        lines.append("✅ Kondisi saat tutup: normal." if not issues else "⚠️ Kondisi saat tutup:")
        lines += [f"{SEV_ICON.get(v['severity'], '•')} {v['msg']}" for v in issues.values()]
        if snap.get("devices"):
            lines.append("📶 " + " · ".join(f"{n} {'✅' if x.get('received') else '🔴'}" for n, x in snap["devices"].items()))
    devs = d.get("devices") or {}
    used = [v for v in devs.values() if v[0] + v[1] >= 1e6]
    lines += ["", _connected_line(snap, 0) if not snap.get("unreachable") else "📱 Perangkat terhubung: -",
              f"💻 Perangkat yang memakai internet hari ini: *{len(used)}*",
              f"📦 Total pemakaian (perkiraan): *{fmt_bytes(sum(v[0] + v[1] for v in devs.values()))}*"]
    if d.get("rtt_n"):
        lines.append(f"🌐 Ping rata-rata {d['rtt_sum'] / d['rtt_n']:.0f} ms")
    rank = ranking(devs)
    lines += ["", f"🏆 *Peringkat {config.TOP_N} pemakai terbanyak hari ini:*"] + (rank or ["Belum ada data pemakaian."])
    today = now.strftime("%Y-%m-%d")
    inc = [x for x in state.get("history", []) if str(x.get("start", "")).startswith(today)
           and x.get("severity") in ("kritis", "peringatan")]
    putus = [x for x in inc if x.get("key") == "internet_down"]
    lines += ["", f"📜 Gangguan hari ini: *{len(inc)}*"]
    if putus:
        lines.append(f"🔴 Internet putus {len(putus)}x, total ±{sum(x.get('duration_min') or 0 for x in putus)} menit")
    lines += [f"• {str(x['start'])[11:16]} {x['msg']}" for x in inc[-5:]]
    lines += ["", "Terima kasih, selamat beristirahat 🙏"]
    return "\n".join(lines)


def send_closing(state: dict, slot: str, dry_run: bool = False) -> str:
    message = closing_message(state)
    if config.ALERT_GROUP:
        deliver(state, message, dry_run, group=True)
    else:
        log.warning("Grup gangguan belum diatur (ATUR_GRUP_ALERT.bat) — laporan tutup dikirim ke nomor pemilik.")
        deliver(state, message, dry_run)
    state.setdefault("closing_sent", {})[slot] = datetime.now().strftime("%Y-%m-%d")
    log.info(f"Laporan tutup operasional jam {slot} dikirim.")
    return message


def _report_due(state: dict) -> bool:
    if not config.REPORT_TIME:
        return False
    now = datetime.now()
    try:
        hh, mm = (int(x) for x in config.REPORT_TIME.split(":"))
    except ValueError:
        return False
    return (now.hour, now.minute) >= (hh, mm) and state.get("last_report_date") != now.strftime("%Y-%m-%d")


def run_loop(dry_run: bool = False) -> None:
    log.info(f"Agent MikroTik mulai — router {config.HOST}:{config.PORT}, interval {config.INTERVAL_SEC} dtk.")
    if config.ASK_PORT:
        from . import ask
        ask.start_server(config.ASK_PORT)
    while True:
        started = time.time()
        state = load_state()
        try:
            poll(state, dry_run)
            if _report_due(state):
                report(state, dry_run)
            ym = monthly_due(state)
            if ym:
                send_monthly(state, ym, dry_run)
            if config.BACKUP_TIME:
                from . import backup
                backup.run_if_due(state, dry_run)
            slot = closing_due(state)
            if slot:
                send_closing(state, slot, dry_run)
            slot = status_due(state)
            if slot:
                send_status(state, slot, dry_run)
        except Exception:
            log.exception("Error tak terduga di siklus polling (lanjut ke siklus berikutnya).")
        finally:
            save_state(state)
        time.sleep(max(5, config.INTERVAL_SEC - (time.time() - started)))
