"""Tanya pintar TANPA AI: memahami pertanyaan bahasa sehari-hari lalu menjawab dari data router.

Cara kerja (semuanya di komputer ini, tanpa internet, tanpa biaya):
1. Teks dirapikan: huruf kecil, singkatan/kata gaul diseragamkan ("lemot" → "lambat",
   "gmn" → "gimana"), akhiran -nya/-kah/-lah dibuang, salah ketik ringan dikoreksi.
2. Tiap "niat" (status, kenapa lambat, siapa paling boros, kuota, perangkat, ...) diberi
   skor dari kata kunci yang cocok. Niat dengan skor tertinggi yang dijawab.
3. Nama perangkat (dari DHCP) & IP dikenali, jadi "laptop budi pakai berapa hari ini?"
   menjawab khusus untuk perangkat itu.
4. Pertanyaan yang tidak dipahami → jawaban "belum paham" + contoh. Obrolan biasa yang bukan
   pertanyaan → tidak dibalas.

Modul ini HANYA MEMBACA router. Perintah mengubah (#bw) diurus bandwidth.py dengan PIN.
"""
from __future__ import annotations
import copy
import difflib
import logging
import re
import time
from datetime import datetime, timedelta

from . import agent, checks, config, routeros

log = logging.getLogger("mikrotik_agent")

# ── kosakata ────────────────────────────────────────────────────────────────
# kata tidak baku / singkatan / sinonim → kata dasar yang dipakai di daftar niat
SYN = {
    "lemot": "lambat", "lelet": "lambat", "lola": "lambat", "pelan": "lambat", "lag": "lambat",
    "ngelag": "lambat", "nge-lag": "lambat", "buffering": "lambat", "loading": "lambat", "slow": "lambat",
    "inet": "internet", "net": "internet", "wifi": "internet", "wi-fi": "internet", "wifinya": "internet",
    "jaringan": "internet", "koneksi": "internet", "konek": "terhubung", "connect": "terhubung",
    "connected": "terhubung", "tersambung": "terhubung", "nyambung": "terhubung", "sinyal": "internet",
    "mati": "putus", "down": "putus", "offline": "putus", "ilang": "putus", "hilang": "putus", "drop": "putus",
    "error": "gangguan", "trouble": "gangguan", "bermasalah": "gangguan", "masalah": "gangguan",
    "rusak": "gangguan", "problem": "gangguan", "kendala": "gangguan",
    "gmn": "gimana", "gmna": "gimana", "bagaimana": "gimana", "gimana": "gimana", "piye": "gimana",
    "knp": "kenapa", "napa": "kenapa", "mengapa": "kenapa", "kok": "kenapa",
    "brp": "berapa", "brapa": "berapa", "sapa": "siapa", "spa": "siapa", "kpn": "kapan",
    "nyedot": "boros", "sedot": "boros", "rakus": "boros", "makan": "boros", "ngabisin": "boros",
    "terbanyak": "terbesar", "tertinggi": "terbesar", "paling": "paling", "berat": "boros",
    "pemakaian": "kuota", "penggunaan": "kuota", "terpakai": "kuota", "usage": "kuota", "data": "kuota",
    "device": "perangkat", "devices": "perangkat", "klien": "perangkat", "client": "perangkat",
    "user": "perangkat", "pengguna": "perangkat",
    "speed": "kecepatan", "traffic": "trafik", "trafic": "trafik", "throughput": "kecepatan",
    "restart": "reboot", "direstart": "reboot", "booting": "reboot", "nyala": "uptime", "hidup": "uptime",
    "memori": "ram", "memory": "ram", "temperatur": "suhu", "panas": "suhu", "temperature": "suhu",
    "processor": "cpu", "prosesor": "cpu", "load": "beban",
    "history": "riwayat", "log": "riwayat", "catatan": "riwayat", "rekap": "riwayat",
    "provider": "isp", "indihome": "isp", "biznet": "isp", "firstmedia": "isp", "myrepublic": "isp",
    "iconnet": "isp", "starlink": "isp", "failover": "cadangan", "jalur": "cadangan",
    "config": "konfigurasi", "konfig": "konfigurasi", "setting": "pengaturan", "settingan": "pengaturan",
    "mengubah": "ubah", "merubah": "ubah", "rubah": "ubah", "ganti": "ubah", "diganti": "diubah", "dirubah": "diubah",
    "asing": "baru", "nyusup": "baru", "penyusup": "baru", "unknown": "baru", "bulanan": "bulan", "sla": "bulan",
    "hacker": "bobol", "hack": "bobol", "dibobol": "bobol", "keamanan": "bobol", "winbox": "login",
    "limit": "batas", "dibatasi": "batas", "pembatasan": "batas", "queue": "batas", "antrian": "batas",
    "ngecek": "cek", "check": "cek", "periksa": "cek", "tolong": "", "dong": "", "ya": "", "yah": "",
    "sih": "", "nih": "", "deh": "", "kah": "", "min": "", "mas": "", "pak": "", "bang": "", "kak": "",
    "gak": "tidak", "ga": "tidak", "nggak": "tidak", "ngga": "tidak", "enggak": "tidak", "tdk": "tidak",
    "gabisa": "tidak bisa", "gbs": "tidak bisa", "gk": "tidak", "g": "tidak",
    "skrg": "sekarang", "skrng": "sekarang", "sekarang": "sekarang", "td": "tadi", "kmrn": "kemarin",
    "hr": "hari", "makasih": "terimakasih", "makasi": "terimakasih", "thanks": "terimakasih",
    "thx": "terimakasih", "tq": "terimakasih", "trims": "terimakasih", "nuhun": "terimakasih",
}

# niat → {kata dasar: bobot}
INTENTS: dict[str, dict[str, float]] = {
    "diagnosa": {"lambat": 4, "putus": 3, "gangguan": 3, "kenapa": 1.5, "tidak": 0.5, "bisa": 0.5,
                 "internet": 1, "buka": 0.5, "susah": 2},
    "status":   {"status": 4, "kondisi": 4, "aman": 2.5, "normal": 2.5, "sehat": 2.5, "lancar": 2.5,
                 "gimana": 1, "cek": 2, "internet": 1, "router": 1, "mikrotik": 1},
    "top":      {"boros": 4, "terbesar": 2, "paling": 1, "bandwidth": 1.5, "download": 2, "streaming": 2,
                 "nonton": 2, "youtube": 1.5, "siapa": 1, "sekarang": 0.5, "top": 4},
    "kuota":    {"kuota": 4, "total": 1.5, "gb": 2, "habis": 1.5, "hari": 1, "pakai": 1.5, "mb": 2},
    "perangkat": {"perangkat": 3, "terhubung": 3, "daftar": 1.5, "berapa": 1, "siapa": 1, "online": 1.5,
                  "jumlah": 1.5},
    "uptime":   {"uptime": 4, "reboot": 4, "lama": 1, "kapan": 1, "terakhir": 1, "router": 0.5},
    "resource": {"cpu": 4, "ram": 4, "suhu": 4, "beban": 3, "storage": 3, "disk": 3, "router": 0.5},
    "riwayat":  {"riwayat": 4, "tadi": 2, "kemarin": 2.5, "sering": 2, "pernah": 2, "minggu": 2,
                 "kapan": 1, "putus": 1, "gangguan": 1, "berapa": 0.5, "kali": 1.5},
    "kecepatan": {"kecepatan": 4, "trafik": 4, "mbps": 3, "bandwidth": 1.5, "sekarang": 0.5, "upload": 1.5,
                  "download": 1},
    "isp":      {"isp": 4, "cadangan": 4, "modem": 2, "gateway": 3, "pakai": 0.5, "lewat": 1, "backup": 1},
    "baru":     {"baru": 4, "perangkat": 1, "masuk": 1.5, "kenal": 1.5},
    "bulanan":  {"bulan": 4, "isp": 1, "putus": 0.5, "uptime": 0.5, "laporan": 1},
    "konfigurasi": {"konfigurasi": 3, "pengaturan": 2.5, "backup": 3, "diubah": 3, "ubah": 2.5,
                    "perubahan": 3, "router": 0.5},
    "login":    {"login": 4, "bobol": 4, "password": 2, "masuk": 1, "gagal": 1.5, "coba": 1},
    "batas":    {"batas": 4, "bw": 2, "dikurangi": 1},
    "ping":     {"ping": 4, "akses": 2, "buka": 1.5, "bisa": 0.5, "tidak": 0.5},
}
THRESHOLD = 2.5
# kata yang tidak dianggap nama perangkat
STOP = {"yang", "ini", "itu", "di", "ke", "dari", "dan", "atau", "apa", "apakah", "ada", "saya", "kita", "kami",
        "lagi", "sudah", "udah", "belum", "mau", "bisa", "tidak", "untuk", "buat", "sama", "dengan", "jam",
        "berapa", "siapa", "kapan", "gimana", "kenapa", "hari", "sekarang", "tadi", "kemarin", "pakai",
        "pake", "dipakai", "kantor", "semua", "aja", "saja", "info", "tau", "tahu", "lihat", "liat", "tampilkan",
        "kasih", "minta", "coba", "the", "punya", "milik", "nya", "banyak", "sedang", "masih", "bgt", "banget",
        "dah", "udh", "sdh", "juga", "yg", "aku", "gue", "gua", "kalian", "bener", "benar", "terus", "trus",
        "mulu", "sangat", "agak", "lumayan", "kenapa", "jadi", "kayak", "kaya", "kayaknya", "sepertinya", "lho",
        "kan", "loh", "dulu", "ayo", "please", "plis", "nanya", "tanya"}
GREET = {"halo", "hallo", "hai", "hi", "hey", "pagi", "siang", "sore", "malam", "assalamualaikum", "permisi",
         "selamat", "bot", "p", "test", "tes", "ping?"}
QWORDS = {"apa", "apakah", "kenapa", "gimana", "berapa", "siapa", "kapan", "mana", "bisa", "cek", "tolong",
          "info", "kok", "knp", "gmn", "brp"}
SITES = {"google": "google.com", "youtube": "youtube.com", "facebook": "facebook.com", "fb": "facebook.com",
         "instagram": "instagram.com", "ig": "instagram.com", "tiktok": "tiktok.com", "whatsapp": "whatsapp.com",
         "wa": "web.whatsapp.com", "netflix": "netflix.com", "shopee": "shopee.co.id", "tokopedia": "tokopedia.com",
         "zoom": "zoom.us", "gmail": "gmail.com"}
IP_RE = re.compile(r"\b(\d{1,3}(?:\.\d{1,3}){3})\b")
DOMAIN_RE = re.compile(r"\b((?:[a-z0-9-]+\.)+(?:com|net|org|id|co|io|us|go|ac|sch|tv|me|app|dev)(?:\.[a-z]{2})?)\b")

_VOCAB = sorted({w for d in INTENTS.values() for w in d} | set(SYN) | GREET)


def _stem(w: str) -> str:
    for suf in ("nya", "kah", "lah"):
        if len(w) > len(suf) + 3 and w.endswith(suf):
            return w[: -len(suf)]
    return w


def tokens(text: str) -> list[str]:
    """Rapikan teks → daftar kata dasar."""
    t = (text or "").lower()
    t = IP_RE.sub(" ", t)
    t = re.sub(r"[^a-z0-9\-\s]", " ", t)
    out: list[str] = []
    for w in t.split():
        w = _stem(w.strip("-"))
        if not w:
            continue
        if w not in SYN and not any(w in d for d in INTENTS.values()) and len(w) >= 5:
            near = difflib.get_close_matches(w, _VOCAB, n=1, cutoff=0.85)  # salah ketik ringan
            if near:
                w = near[0]
        w = SYN.get(w, w)
        out.extend(x for x in w.split() if x)
    return out


def classify(text: str) -> tuple[str | None, float, dict]:
    toks = tokens(text)
    scores = {name: sum(wt for k, wt in kw.items() if k in toks) for name, kw in INTENTS.items()}
    # frasa khusus
    if "tidak" in toks and "bisa" in toks and ("internet" in toks or "buka" in toks or "akses" in toks):
        scores["diagnosa"] += 3
    if "internet" in toks and any(w in toks for w in ("gimana", "aman", "normal", "lancar")):
        scores["status"] += 1
    if "hari" in toks and "ini" in toks:
        scores["kuota"] += 1.5
    if _target(text) and any(w in toks for w in ("buka", "akses", "bisa", "ping", "cek", "tidak")):
        scores["ping"] += 3
    if "kemarin" in toks or "tadi" in toks:
        scores["riwayat"] += 1 if ("putus" in toks or "gangguan" in toks) else 0
    if "bulan" in toks:
        scores["bulanan"] += 2
    if "backup" in toks and ("isp" in toks or "internet" in toks or "jalur" in (text or "").lower()):
        scores["isp"] += 3
    if ("berapa" in toks or "jumlah" in toks) and "perangkat" in toks:
        scores["perangkat"] += 1
    if "sekarang" in toks and "siapa" in toks and ("boros" in toks or "bandwidth" in toks or "download" in toks):
        scores["top"] += 1
    best = max(scores, key=lambda k: scores[k])
    return (best if scores[best] >= THRESHOLD else None), scores[best], {"tokens": toks, "scores": scores}


def looks_like_question(text: str) -> bool:
    t = (text or "").strip().lower()
    if not t:
        return False
    first = re.split(r"\W+", t, maxsplit=1)[0]
    return t.endswith("?") or first in QWORDS


# ── pengenalan perangkat & alamat ───────────────────────────────────────────
def _leases(api) -> list[dict]:
    out = []
    for r in routeros._rows(api, "ip", "dhcp-server", "lease"):
        ip = r.get("active-address") or r.get("address")
        if not ip:
            continue
        name = r.get("comment") or r.get("host-name") or r.get("active-mac-address") or r.get("mac-address") or ip
        out.append({"ip": str(ip), "name": str(name), "mac": r.get("active-mac-address") or r.get("mac-address"),
                    "status": r.get("status"), "last_seen": r.get("last-seen"), "host": r.get("host-name")})
    return out


def _known(api) -> list[dict]:
    """Lease DHCP + perangkat yang dipantau (MIKROTIK_DEVICES, bisa ber-IP statis)."""
    leases = _leases(api) if api is not None else []
    by_ip = {d["ip"]: d for d in leases}
    for name, target in config.DEVICES.items():
        ip, _port = routeros.split_target(target)
        if ip in by_ip:
            by_ip[ip].update(name=name, monitored=True, target=target)
        else:
            leases.append({"ip": ip, "name": name, "mac": None, "status": None, "last_seen": None,
                           "host": None, "monitored": True, "target": target})
    return leases


def _norm(s: str) -> str:
    return " ".join(re.split(r"[^a-z0-9]+", (s or "").lower())).strip()


def mentions_monitored(text: str) -> bool:
    q = f" {_norm(text)} "
    return any(f" {_norm(n)} " in q for n in config.DEVICES)


def _name_words(s: str) -> set[str]:
    return {w for w in re.split(r"[^a-z0-9]+", (s or "").lower()) if len(w) >= 3}


def match_devices(text: str, leases: list[dict]) -> list[dict]:
    """Perangkat yang disebut di pertanyaan (lewat IP atau nama)."""
    ips = set(IP_RE.findall(text or ""))
    if ips:
        return [d for d in leases if d["ip"] in ips] or [{"ip": ip, "name": ip, "mac": None, "status": None,
                                                           "last_seen": None, "host": None} for ip in ips]
    q = f" {_norm(text)} "
    exact = [d for d in leases if len(_norm(d["name"])) >= 3 and f" {_norm(d['name'])} " in q]
    if exact:  # nama lengkap disebut, mis. "BVR LT 1" → pasti perangkat itu
        longest = max(len(_norm(d["name"])) for d in exact)
        return [d for d in exact if len(_norm(d["name"])) == longest]
    intent_words = {w for d in INTENTS.values() for w in d} | set(SYN) | set(SYN.values()) | STOP | GREET
    words = [w for w in re.split(r"[^a-z0-9]+", (text or "").lower()) if len(w) >= 3]
    words = [_stem(w) for w in words if _stem(w) not in intent_words]
    if not words:
        return []
    scored = []
    for d in leases:
        nw = _name_words(d["name"]) | _name_words(d.get("host") or "")
        hit = 0.0
        for w in words:
            if w in nw:
                hit += 1
            elif any(len(n) >= 4 and (n.startswith(w) or w.startswith(n)) for n in nw):
                hit += 0.8
            elif difflib.get_close_matches(w, list(nw), n=1, cutoff=0.8):
                hit += 0.6
        if hit:
            scored.append((hit, d))
    if not scored:
        return []
    top = max(s for s, _ in scored)
    return [d for s, d in scored if s == top][:5]


def _target(text: str) -> str | None:
    m = IP_RE.search(text or "")
    if m:
        return m.group(1)
    low = (text or "").lower()
    m = DOMAIN_RE.search(low)
    if m:
        return m.group(1)
    for w in re.split(r"[^a-z0-9]+", low):
        if w in SITES:
            return SITES[w]
    return None


# ── pengukuran ──────────────────────────────────────────────────────────────
def _wan_names(snap: dict) -> list[str]:
    if config.WAN_CAPACITY:
        return list(config.WAN_CAPACITY)
    ifs = snap.get("interfaces") or []
    named = [i["name"] for i in ifs if re.search(r"isp|wan|internet|modem", str(i.get("comment") or ""), re.I)]
    return named or [i["name"] for i in ifs if str(i.get("name", "")).startswith(("ether1", "pppoe", "lte", "wlan1"))][:2]


def measure(api, seconds: float = 4) -> dict:
    """Satu kali ukur (satu jeda): laju per interface + pemakai bandwidth per perangkat."""
    ifa = {r.get("name"): r for r in routeros._rows(api, "interface")}
    try:
        ca = routeros.conn_sample(api)
    except Exception:
        ca = None
    t0 = time.time()
    time.sleep(seconds)
    ifb = {r.get("name"): r for r in routeros._rows(api, "interface")}
    try:
        cb = routeros.conn_sample(api) if ca is not None else None
    except Exception:
        cb = None
    dt = max(0.5, time.time() - t0)
    rates = {}
    for name, rb in ifb.items():
        ra = ifa.get(name)
        if not ra:
            continue
        rx = (routeros._num(rb.get("rx-byte")) or 0) - (routeros._num(ra.get("rx-byte")) or 0)
        tx = (routeros._num(rb.get("tx-byte")) or 0) - (routeros._num(ra.get("tx-byte")) or 0)
        if rx >= 0 and tx >= 0:
            rates[str(name)] = {"rx_bps": rx * 8 / dt, "tx_bps": tx * 8 / dt}
    devices = []
    if ca is not None and cb is not None:
        names = routeros.device_names(api)
        for ip, (down, up) in routeros.usage_delta(ca, cb).items():
            if down + up > 0:
                devices.append({"ip": ip, "name": names.get(ip, {}).get("name", ip),
                                "down_bps": down * 8 / dt, "up_bps": up * 8 / dt})
        devices.sort(key=lambda r: -(r["down_bps"] + r["up_bps"]))
    return {"rates": rates, "devices": devices}


def _util(snap: dict, rates: dict) -> list[tuple[str, float, float, float | None]]:
    """[(wan, down_bps, up_bps, persen_terpakai|None)] — RX di port WAN = download."""
    out = []
    for w in _wan_names(snap):
        r = rates.get(w)
        if not r:
            continue
        cap = config.WAN_CAPACITY.get(w)
        pct = max(r["rx_bps"], r["tx_bps"]) / (cap * 1e6) * 100 if cap else None
        out.append((w, r["rx_bps"], r["tx_bps"], pct))
    return out


def _ping_line(snap: dict) -> str:
    parts = []
    for t, p in (snap.get("ping") or {}).items():
        avg = p.get("avg_ms")
        parts.append(f"{t} {'-' if avg is None else f'{avg:.0f} ms'} (loss {p.get('loss_pct', 0):.0f}%)")
    return ", ".join(parts)


def _rate_val(v) -> float:
    m = re.fullmatch(r"\s*([\d.]+)\s*([kmg]?)\s*", str(v or "0").lower())
    if not m:
        return 0.0
    return float(m.group(1)) * {"": 1, "k": 1e3, "m": 1e6, "g": 1e9}[m.group(2)]


def _limit(max_limit) -> str:
    up, _, down = str(max_limit or "0/0").partition("/")
    return f"↑{agent.fmt_rate(_rate_val(up))} ↓{agent.fmt_rate(_rate_val(down))}"


def _queue_for(api, ip: str) -> str | None:
    try:
        for q in routeros._rows(api, "queue", "simple"):
            targets = [t.split("/")[0].strip() for t in str(q.get("target", "")).split(",")]
            if ip in targets and not routeros._bool(q.get("disabled")):
                return f"{_limit(q.get('max-limit'))} (queue {q.get('name')})"
    except Exception:
        return None
    return None


# ── jawaban per niat ────────────────────────────────────────────────────────
def _label(snap: dict) -> str:
    return snap.get("identity") or config.ROUTER_NAME or config.HOST


def ans_diagnosa(api, snap: dict, text: str) -> str:
    issues, _ = checks.evaluate(snap, copy.deepcopy(agent.load_state()))
    sebab, saran = [], []
    if "internet_down" in issues:
        sebab.append("🔴 *Internet dari router putus total*: ping ke " + ", ".join(config.PING_TARGETS) + " tidak dibalas.")
        saran += ["Cek lampu modem/ONT (LOS merah = kabel fiber bermasalah).", "Matikan-nyalakan modem ISP, tunggu 3 menit.",
                  "Kalau masih putus, hubungi ISP."]
    for k, v in issues.items():
        if k.startswith("iface_down:"):
            sebab.append(f"🔴 {v['msg']} Kabel/port itu tidak tersambung.")
            saran.append(f"Cek kabel di port {k.split(':', 1)[1]} dan perangkat di ujungnya (modem/switch/AP).")
    for k, v in issues.items():
        if k.startswith("device_down:"):
            sebab.append(f"🔴 {v['msg']}")
            saran.append(f"Cek {k.split(':', 1)[1]}: lampu menyala? Cabut-colok adaptornya, cek kabel LAN ke switch/MikroTik.")
    if "no_default_route" in issues:
        sebab.append("🔴 Router tidak punya jalur ke internet (default route tidak aktif).")
        saran.append("Cek koneksi PPPoE/DHCP client ke ISP di router.")
    if "failover_active" in issues:
        sebab.append(f"🟠 {issues['failover_active']['msg']} Jalur cadangan biasanya lebih lambat.")
    for k, v in issues.items():
        if k.startswith(("ping_loss:", "ping_rtt:")):
            sebab.append(f"🟠 {v['msg']}")
    if any(k.startswith(("ping_loss:", "ping_rtt:")) for k in issues) and "internet_down" not in issues:
        saran.append("Internet tidak stabil dari sisi ISP. Kalau berlangsung lama, laporkan ke ISP.")
    if "cpu_high" in issues:
        sebab.append(f"🟠 {issues['cpu_high']['msg']} Router kewalahan.")
        saran.append("Cek perangkat yang paling boros di bawah, atau aktifkan FastTrack.")

    m = measure(api, 4) if "internet_down" not in issues else {"rates": {}, "devices": []}
    util = _util(snap, m["rates"])
    full = [u for u in util if u[3] is not None and u[3] >= config.WAN_UTIL_PCT]
    for w, rx, tx, pct in full:
        sebab.append(f"🟠 *Bandwidth {w} hampir penuh*: ↓{agent.fmt_rate(rx)} ↑{agent.fmt_rate(tx)} "
                     f"({pct:.0f}% dari {config.WAN_CAPACITY[w]:g} Mbps).")
    if full and m["devices"]:
        saran.append("Batasi perangkat yang paling boros dengan perintah #bw, atau minta penggunanya berhenti download/streaming.")

    lines = [f"🩺 *Hasil cek jaringan — {_label(snap)}*"]
    if sebab:
        lines += ["", "*Yang saya temukan:*"] + sebab
    else:
        lines += ["", "✅ Dari sisi router *normal*:",
                  f"• Internet tersambung, ping {_ping_line(snap)}"]
        for w, rx, tx, pct in util:
            lines.append(f"• {w}: ↓{agent.fmt_rate(rx)} ↑{agent.fmt_rate(tx)}"
                         + (f" ({pct:.0f}% terpakai)" if pct is not None else ""))
        saran += ["Kalau masih lambat di satu HP/laptop, kemungkinan sinyal WiFi lemah: dekatkan ke access point.",
                  "Matikan lalu nyalakan lagi WiFi di perangkat itu.",
                  "Ketik nama perangkatnya (contoh: *laptop budi*) untuk cek perangkat itu."]
    if m["devices"]:
        lines += ["", "*Pemakai bandwidth terbesar saat ini:*"]
        lines += [f"{i}. {d['name']} ({d['ip']}) ↓{agent.fmt_rate(d['down_bps'])} ↑{agent.fmt_rate(d['up_bps'])}"
                  for i, d in enumerate(m["devices"][:3], 1)]
    if saran:
        lines += ["", "*Saran:*"] + [f"• {s}" for s in dict.fromkeys(saran)]
    return "\n".join(lines)


def ans_status(api, snap: dict, text: str) -> str:
    issues, _ = checks.evaluate(snap, copy.deepcopy(agent.load_state()))
    res = snap.get("resource") or {}
    lines = [f"📡 *Status {_label(snap)}*",
             "✅ Semua normal." if not issues else f"⚠️ Ada {len(issues)} hal yang perlu diperhatikan:"]
    lines += [f"{agent.SEV_ICON.get(v['severity'], '•')} {v['msg']}" for v in issues.values()]
    lines += ["", f"🌐 Internet: ping {_ping_line(snap)}",
              f"🖥️ CPU {res.get('cpu_load') or 0:.0f}% · RAM sisa {res.get('mem_free_pct') or 0:.0f}% · nyala {res.get('uptime')}"]
    if snap.get("dhcp"):
        lines.append(f"📱 Perangkat terhubung: {snap['dhcp']['bound']}")
    if snap.get("devices"):
        lines.append("📶 " + " · ".join(f"{n} {'✅' if d.get('received') else '🔴'}" for n, d in snap["devices"].items()))
    return "\n".join(lines)


def ans_top(api, snap: dict, text: str) -> str:
    rows = measure(api, 5)["devices"]
    if not rows:
        return "Tidak ada trafik internet dari perangkat LAN saat ini (atau tabel koneksi tidak terbaca)."
    return "📊 *Pemakai bandwidth terbesar (5 detik terakhir):*\n" + "\n".join(
        f"{i}. {d['name']} ({d['ip']}) ↓{agent.fmt_rate(d['down_bps'])} ↑{agent.fmt_rate(d['up_bps'])}"
        for i, d in enumerate(rows[:10], 1))


def ans_kuota(api, snap: dict, text: str) -> str:
    d = agent.load_state().get("daily") or {}
    devs = sorted((d.get("devices") or {}).items(), key=lambda x: -(x[1][0] + x[1][1]))
    if not devs:
        return "Belum ada data pemakaian. Agent perlu berjalan beberapa menit dulu."
    since = datetime.fromtimestamp(d["since"]).strftime("%d/%m %H:%M") if d.get("since") else "laporan terakhir"
    tot_d = sum(v[0] for _, v in devs)
    tot_u = sum(v[1] for _, v in devs)
    lines = [f"📦 *Pemakaian sejak {since} (perkiraan)*", f"Total: ↓{agent.fmt_bytes(tot_d)} ↑{agent.fmt_bytes(tot_u)}", ""]
    lines += [f"{i}. {info[2] or ip}: ↓{agent.fmt_bytes(info[0])} ↑{agent.fmt_bytes(info[1])}"
              for i, (ip, info) in enumerate(devs[:10], 1)]
    return "\n".join(lines)


def ans_perangkat(api, snap: dict, text: str) -> str:
    leases = _leases(api)
    bound = [d for d in leases if d["status"] == "bound"]
    lines = [f"📱 *Perangkat terhubung: {len(bound)}* (dari {len(leases)} yang tercatat di DHCP)"]
    lines += [f"• {d['name']} — {d['ip']}" for d in sorted(bound, key=lambda x: x["name"].lower())[:25]]
    if len(bound) > 25:
        lines.append(f"... dan {len(bound) - 25} lainnya.")
    lines += ["", "Ketik nama atau IP perangkat untuk detailnya (contoh: *kasir* atau *192.168.3.25*)."]
    return "\n".join(lines)


def ans_uptime(api, snap: dict, text: str) -> str:
    res = snap.get("resource") or {}
    up = res.get("uptime_sec")
    if up is None:
        return "Uptime router tidak terbaca."
    since = (datetime.now() - timedelta(seconds=up)).strftime("%d/%m/%Y %H:%M")
    return f"⏱️ Router {_label(snap)} sudah menyala {res.get('uptime')}.\nTerakhir restart/nyala: {since}."


def ans_resource(api, snap: dict, text: str) -> str:
    res = snap.get("resource") or {}
    lines = [f"🖥️ *Kondisi router {_label(snap)}*",
             f"CPU: {res.get('cpu_load') or 0:.0f}% (ambang {config.CPU_PCT}%)",
             f"RAM sisa: {res.get('mem_free_pct') or 0:.0f}% dari {res.get('mem_total_mb') or '-'} MB"]
    if res.get("disk_free_pct") is not None:
        lines.append(f"Storage sisa: {res['disk_free_pct']:.0f}%")
    for k, v in (snap.get("health") or {}).items():
        if "temp" in k:
            lines.append(f"Suhu {k}: {v:.0f}°C")
    lines.append(f"Model: {res.get('board')} · RouterOS {res.get('version')}")
    return "\n".join(lines)


def ans_riwayat(api, snap: dict, text: str) -> str:
    st = agent.load_state()
    hist = st.get("history") or []
    toks = tokens(text)
    today = datetime.now().date()
    if "kemarin" in toks:
        day, judul = today - timedelta(days=1), "kemarin"
        hist = [h for h in hist if str(h.get("start", "")).startswith(day.isoformat())]
    elif "minggu" in toks:
        cut = (today - timedelta(days=7)).isoformat()
        hist, judul = [h for h in hist if str(h.get("start", "")) >= cut], "7 hari terakhir"
    elif "hari" in toks or "tadi" in toks:
        hist, judul = [h for h in hist if str(h.get("start", "")).startswith(today.isoformat())], "hari ini"
    else:
        hist, judul = hist[-10:], "terakhir"
    active = list((st.get("active") or {}).values())
    lines = [f"📜 *Riwayat gangguan {judul}*"]
    if active:
        lines += ["", "*Masih berlangsung:*"] + [f"{agent.SEV_ICON.get(a['severity'], '•')} {a['msg']}" for a in active]
    if not hist:
        lines.append("✅ Tidak ada gangguan tercatat.")
    else:
        putus = sum(1 for h in hist if h.get("key") == "internet_down")
        if putus:
            lines.append(f"Internet putus {putus} kali.")
        for h in hist[-10:]:
            start = str(h.get("start", "")).replace("T", " ")[5:]
            dur = f", {h['duration_min']} menit" if h.get("end") else ""
            lines.append(f"{agent.SEV_ICON.get(h.get('severity'), '•')} {start}{dur}: {h.get('msg')}")
    return "\n".join(lines)


def ans_kecepatan(api, snap: dict, text: str) -> str:
    m = measure(api, 3)
    util = _util(snap, m["rates"])
    lines = ["🚀 *Trafik internet saat ini*"]
    if not util:
        busy = sorted(m["rates"].items(), key=lambda x: -(x[1]["rx_bps"] + x[1]["tx_bps"]))[:4]
        lines += [f"• {n}: ↓{agent.fmt_rate(r['rx_bps'])} ↑{agent.fmt_rate(r['tx_bps'])}" for n, r in busy]
    for w, rx, tx, pct in util:
        cap = config.WAN_CAPACITY.get(w)
        lines.append(f"• {w}: ↓{agent.fmt_rate(rx)} ↑{agent.fmt_rate(tx)}"
                     + (f" — {pct:.0f}% dari {cap:g} Mbps" if pct is not None else ""))
    lines.append("\nIni pemakaian saat ini, bukan hasil speedtest.")
    return "\n".join(lines)


def ans_isp(api, snap: dict, text: str) -> str:
    routes = snap.get("default_routes") or []
    if not routes:
        return "🔴 Tidak ada default route. Router tidak punya jalur ke internet."
    lines = ["🌐 *Jalur internet (default route)*"]
    for r in sorted(routes, key=lambda x: x.get("distance") or 0):
        st = "✅ dipakai" if r.get("active") else ("⏸️ nonaktif" if r.get("disabled") else "💤 cadangan/tidak aktif")
        lines.append(f"• {r.get('comment') or r.get('gateway')} (gateway {r.get('gateway')}, distance {r.get('distance'):g}) — {st}"
                     if r.get("distance") is not None else f"• {r.get('comment') or r.get('gateway')} — {st}")
    return "\n".join(lines)


def ans_login(api, snap: dict, text: str) -> str:
    fails = (snap.get("logs") or {}).get("fails") or []
    ok = [r for r in routeros.recent_logs(api, "logged in", 10)]
    lines = ["🔐 *Keamanan login router*"]
    if fails:
        lines.append(f"⚠️ {len(fails)} percobaan login GAGAL di log. Terakhir:")
        lines += [f"• {f.get('time')}: {f.get('message')}" for f in fails[-5:]]
    else:
        lines.append("✅ Tidak ada login gagal di log router.")
    if ok:
        lines += ["", "Login berhasil terakhir:"] + [f"• {r['time']}: {r['message']}" for r in ok[-5:]]
    return "\n".join(lines)


def ans_batas(api, snap: dict, text: str) -> str:
    rows = routeros._rows(api, "queue", "simple")
    if not rows:
        return "Tidak ada batas bandwidth (simple queue) di router."
    lines = ["🚦 *Batas bandwidth di router*"]
    for q in rows[:25]:
        mark = " 🤖" if str(q.get("comment", "")).startswith("dibuat-bot-wa") else ""
        off = " (nonaktif)" if routeros._bool(q.get("disabled")) else ""
        lines.append(f"• {q.get('name')}: {q.get('target')} {_limit(q.get('max-limit'))}{mark}{off}")
    lines.append("\n🤖 = dibuat lewat WhatsApp (#bw)")
    return "\n".join(lines)


def ans_ping(api, snap: dict, text: str) -> str | None:
    tgt = _target(text)
    if not tgt:
        return None
    r = routeros._ping(api, tgt, 4)
    if r.get("received"):
        return (f"🏓 Router *bisa* menjangkau {tgt}: {r['received']}/{r['sent']} balas, "
                f"rata-rata {r['avg_ms'] if r['avg_ms'] is not None else '-'} ms.")
    return f"🔴 Router *tidak bisa* menjangkau {tgt} ({r.get('received', 0)}/{r.get('sent', 0)} balas)."


def ans_device(api, snap: dict, text: str, devs: list[dict], intent: str | None) -> str:
    if len(devs) > 1 and not IP_RE.search(text or ""):
        return "Ada beberapa perangkat yang cocok, sebutkan lebih jelas:\n" + "\n".join(
            f"• {d['name']} — {d['ip']}" for d in devs)
    d = devs[0]
    ip = d["ip"]
    daily = (agent.load_state().get("daily") or {}).get("devices", {}).get(ip)
    status = {"bound": "🟢 terhubung", "waiting": "⚪ tidak terhubung"}.get(d.get("status"), "❔ tidak tercatat di DHCP")
    if d.get("monitored"):
        p = routeros.probe(api, d.get("target") or ip, 3)
        how = f"port {p['port']}" if p.get("port") else "ping"
        status = (f"🟢 menyala ({how} {p['avg_ms']:.0f} ms)" if p.get("received") and p.get("avg_ms") is not None
                  else "🟢 menyala" if p.get("received") else f"🔴 MATI / tidak membalas ({how})")
    lines = [f"💻 *{d['name']}*", f"IP {ip}" + (f" · MAC {d['mac']}" if d.get("mac") else "") + f" · {status}"]
    if d.get("last_seen"):
        lines.append(f"Terakhir terlihat: {d['last_seen']} lalu")
    if intent != "kuota":
        cur = next((x for x in measure(api, 4)["devices"] if x["ip"] == ip), None)
        lines.append(f"Sekarang: ↓{agent.fmt_rate(cur['down_bps'])} ↑{agent.fmt_rate(cur['up_bps'])}" if cur
                     else "Sekarang: tidak ada trafik internet.")
    lines.append(f"Hari ini (perkiraan): ↓{agent.fmt_bytes(daily[0])} ↑{agent.fmt_bytes(daily[1])}" if daily
                 else "Hari ini: belum ada pemakaian tercatat.")
    lim = _queue_for(api, ip)
    lines.append(f"Batas bandwidth: {lim}" if lim else "Batas bandwidth: tidak dibatasi")
    if intent == "batas":
        lines.append(f"Untuk mengubah: #bw PIN batas {ip} 2M/5M  (atau #bw PIN hapus {ip})")
    if intent in ("ping", "diagnosa", None) and d.get("status") == "bound" and not d.get("monitored"):
        p = routeros._ping(api, ip, 3)
        lines.append(f"Ping dari router: {p['avg_ms']:.0f} ms" if p.get("received") and p.get("avg_ms") is not None
                     else "Ping dari router: tidak membalas (bisa karena firewall perangkat).")
    return "\n".join(lines)


def ans_baru(api, snap: dict, text: str) -> str:
    st = agent.load_state()
    rows = st.get("new_devices") or []
    if not config.NEW_DEVICE_ALERT:
        return "Alert perangkat baru sedang dimatikan (MIKROTIK_NEW_DEVICE_ALERT=0)."
    if not rows:
        return "✅ Belum ada perangkat baru sejak pemantauan dimulai."
    today = datetime.now().date().isoformat()
    todays = [r for r in rows if str(r.get("time", "")).startswith(today)]
    show, judul = (todays, "hari ini") if todays else (rows[-10:], "terakhir")
    lines = [f"📱 *Perangkat baru {judul}: {len(show)}*"]
    lines += [f"• {str(r.get('time', ''))[11:16] or str(r.get('time'))} {r.get('name') or 'tanpa nama'} — {r.get('ip')} (MAC {r.get('mac')})"
              for r in show[-15:]]
    lines.append("\nKalau ada yang tidak dikenal, ganti password WiFi atau blokir MAC-nya.")
    return "\n".join(lines)


def ans_bulanan(api, snap: dict, text: str) -> str:
    st = agent.load_state()
    months = st.get("monthly") or {}
    toks = tokens(text)
    now = datetime.now()
    if "kemarin" in toks or "lalu" in (text or "").lower():
        ym, partial = (now.replace(day=1) - timedelta(days=1)).strftime("%Y-%m"), False
    else:
        ym, partial = now.strftime("%Y-%m"), True
    if ym not in months:
        return "Belum ada data untuk bulan itu (pencatatan dimulai sejak fitur ini dipasang)."
    return agent.monthly_message(ym, months[ym], st.get("identity") or config.HOST, partial=partial)


def ans_konfigurasi(api, snap: dict, text: str) -> str:
    st = agent.load_state()
    lines = ["⚙️ *Pengaturan router*"]
    if config.BACKUP_TIME:
        last = st.get("backup_last")
        lines.append(f"💾 Backup terakhir: {last.replace('T', ' ') if last else 'belum ada'} (otomatis tiap hari jam {config.BACKUP_TIME})")
    else:
        lines.append("💾 Backup otomatis belum aktif (jalankan AKTIFKAN_BACKUP.bat di komputer monitor).")
    ch = [h for h in st.get("history") or [] if h.get("key") == "config_changed"][-5:]
    if ch:
        lines += ["", "*Perubahan pengaturan terakhir:*"] + [f"• {str(h['start']).replace('T', ' ')}: "
                                                            f"{h['msg'].replace('⚙️ Pengaturan router DIUBAH: ', '')[:300]}" for h in ch]
    else:
        lines.append("✅ Tidak ada perubahan pengaturan yang tercatat.")
    return "\n".join(lines)


HANDLERS = {
    "diagnosa": ans_diagnosa, "status": ans_status, "top": ans_top, "kuota": ans_kuota,
    "perangkat": ans_perangkat, "uptime": ans_uptime, "resource": ans_resource, "riwayat": ans_riwayat,
    "kecepatan": ans_kecepatan, "isp": ans_isp, "login": ans_login, "batas": ans_batas, "ping": ans_ping,
    "baru": ans_baru, "bulanan": ans_bulanan, "konfigurasi": ans_konfigurasi,
}
NO_ROUTER = {"kuota", "riwayat", "baru", "bulanan", "konfigurasi"}  # bisa dijawab dari catatan agent walau router tak terjangkau
# niat yang menyebut perangkat tertentu → jawab per perangkat
DEVICE_INTENTS = {None, "kuota", "top", "kecepatan", "diagnosa", "ping", "batas", "perangkat", "status"}

EXAMPLES = ("• kenapa internet lemot?\n• internet aman?\n• siapa yang paling boros?\n• pemakaian hari ini\n"
            "• berapa perangkat yang konek?\n• laptop budi pakai berapa?\n• bisa buka youtube?\n"
            "• tadi ada gangguan?\n• kapan router terakhir restart?\n• ada perangkat baru?\n"
            "• laporan bulan ini\n• siapa yang ubah setting router?")


def _leftover(text: str) -> list[str]:
    """Kata yang bukan kata kunci/kata umum → kandidat nama perangkat."""
    intent_words = {w for d in INTENTS.values() for w in d} | set(SYN) | set(SYN.values()) | STOP | GREET
    words = [_stem(w) for w in re.split(r"[^a-z0-9]+", (text or "").lower()) if len(w) >= 3]
    return [w for w in words if w not in intent_words and not w.isdigit()]


def answer(text: str) -> str:
    """Jawaban tanya pintar. "" = bukan pertanyaan jaringan (diam / serahkan ke AI)."""
    q = (text or "").strip()
    if not q:
        return ""
    intent, _score, info = classify(q)
    toks = info["tokens"]
    if intent is None and toks and len(toks) <= 3 and all(t in GREET or t == "terimakasih" for t in toks):
        if "terimakasih" in toks:
            return "Sama-sama 🙏"
        return "Halo 👋 Saya asisten jaringan. Tanya saja, misalnya:\n" + EXAMPLES
    has_ip = bool(IP_RE.search(q)) or mentions_monitored(q)
    names = _leftover(q)
    if intent is None:
        # tanpa kata kunci: hanya cek nama perangkat bila jelas ditanyakan / pesan sangat pendek,
        # supaya obrolan biasa tidak dibalas
        short = len(q.split()) <= 2
        want_device = has_ip or (names and (short or looks_like_question(q)))
        if not want_device:
            return ""
    else:
        want_device = intent in DEVICE_INTENTS and (has_ip or bool(names))

    if intent in NO_ROUTER and not want_device:
        return HANDLERS[intent](None, {}, q)

    def run(api):
        if want_device:
            devs = match_devices(q, _known(api))
            if devs:
                return ans_device(api, {}, q, devs, intent)
        if intent is None:
            return ""
        if intent in NO_ROUTER:
            return HANDLERS[intent](None, {}, q)
        if intent == "ping" and not _target(q):
            intent_eff = "diagnosa"  # "bisa akses?" tanpa tujuan → cek umum
        else:
            intent_eff = intent
        return HANDLERS[intent_eff](api, routeros.collect(api), q)

    try:
        return agent.with_router(run) or ""
    except Exception as e:
        log.warning(f"Tanya pintar gagal: {type(e).__name__}: {e}")
        if intent in NO_ROUTER:
            return HANDLERS[intent](None, {}, q)
        if intent is None:
            return ""
        return (f"🔴 Router {config.ROUTER_NAME or config.HOST} tidak bisa dihubungi dari komputer monitor.\n"
                "Cek: listrik router, kabel LAN komputer monitor, atau router sedang restart.")


def not_understood() -> str:
    return "🤔 Maaf, saya belum paham pertanyaannya. Contoh yang bisa saya jawab:\n" + EXAMPLES
