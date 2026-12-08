"""Pengatur bandwidth per IP lewat WhatsApp — dengan pengaman berlapis.

FORMAT PERINTAH (chat PRIBADI ke bot, huruf besar/kecil bebas):
    #bw <PIN> batas <IP> <UPLOAD>/<DOWNLOAD>   cth: #bw 482913 batas 192.168.3.25 2M/5M
    #bw <PIN> batas <IP> <KECEPATAN>           cth: #bw 482913 batas 192.168.3.25 5M  (naik & turun sama)
    #bw <PIN> hapus <IP>                       cth: #bw 482913 hapus 192.168.3.25
    #bw <PIN> daftar                           lihat semua batas buatan bot
Lalu balas kode konfirmasi:  ya <KODE>   (atau: batal)

PENGAMAN:
  1. Pesan yang tidak diawali "#bw" TIDAK PERNAH dianggap perintah bandwidth.
  2. Wajib PIN 6 digit (MIKROTIK_BW_PIN). Salah N kali → fitur terkunci sementara.
  3. Setiap perubahan butuh balasan "ya <kode acak 4 digit>" dalam 2 menit.
  4. Hanya dari chat pribadi nomor yang diizinkan; perintah dari grup ditolak.
  5. IP harus berada di jaringan LAN router & bukan IP router sendiri.
  6. Bot hanya mengubah/menghapus queue BUATANNYA SENDIRI (comment "dibuat-bot-wa").
     Queue manual milik Anda tidak disentuh.
  7. User router terpisah (bw-control) yang hanya boleh login dari PC monitor.
  8. Semua perintah & hasilnya dicatat di logs/bandwidth_audit.log.
"""
from __future__ import annotations
import hmac
import ipaddress
import logging
import os
import re
import secrets
import time
from datetime import datetime

from . import config, routeros
from .checks import _fmt_rate

log = logging.getLogger("mikrotik_agent")

PREFIX_RE = re.compile(r"^\s*#\s*bw\b", re.IGNORECASE)
TAG = "dibuat-bot-wa"

HELP = f"""🔧 *Format perintah atur bandwidth*
• *#bw PIN batas IP UPLOAD/DOWNLOAD*
   contoh: #bw 123456 batas 192.168.3.25 2M/5M
• *#bw PIN batas IP KECEPATAN* (upload = download)
   contoh: #bw 123456 batas 192.168.3.25 5M
• *#bw PIN hapus IP*
• *#bw PIN daftar*
Satuan: k (kbps), M (Mbps), G (Gbps). Setelah itu balas kode konfirmasi *ya XXXX*."""

# state di memori proses agent
_pending: dict[str, dict] = {}       # sender → perintah menunggu konfirmasi
_fails: list[float] = []             # waktu PIN salah
_locked_until = 0.0
_offers: dict[str, dict] = {}        # kode → tawaran pembatasan dari agent (bukan dari perintah)
_offered: dict[str, float] = {}      # ip → waktu terakhir ditawarkan (anti spam)


# ── util ────────────────────────────────────────────────────────────────────
def audit(sender: str, text: str) -> None:
    os.makedirs(config.LOG_DIR, exist_ok=True)
    line = f"{datetime.now():%Y-%m-%d %H:%M:%S} [{sender}] {text}"
    with open(os.path.join(config.LOG_DIR, "bandwidth_audit.log"), "a", encoding="utf-8") as f:
        f.write(line + "\n")
    log.info(f"[bandwidth] {line}")


def parse_rate(s: str) -> int | None:
    """'2M' → 2000000 bit/s; None kalau format salah atau di luar batas aman."""
    m = re.fullmatch(r"(\d+(?:[.,]\d+)?)\s*([kmg])?(?:bps)?", (s or "").strip(), re.IGNORECASE)
    if not m:
        return None
    mult = {"k": 1e3, "m": 1e6, "g": 1e9, None: 1}[(m.group(2) or "").lower() or None]
    bps = int(float(m.group(1).replace(",", ".")) * mult)
    if bps < config.BW_MIN_KBPS * 1000 or bps > config.BW_MAX_MBPS * 1_000_000:
        return None
    return bps


def _sender_key(from_ids) -> str:
    return str((from_ids or ["?"])[0])


def _allowed(from_ids) -> bool:
    ids = {re.sub(r"\D", "", str(i)) for i in (from_ids or [])}
    return bool(ids & set(config.BW_ALLOWED))


def _connect_bw():
    return routeros.connect(config.BW_USER, config.BW_PASSWORD)


def _target_ip(target) -> str:
    return str(target or "").split(",")[0].split("/")[0].strip()


def _queues_for(api, ip: str) -> tuple[dict | None, list[dict]]:
    """(queue buatan bot untuk IP ini, queue LAIN yang juga menarget IP ini)."""
    mine, others = None, []
    for q in routeros._rows(api, "queue", "simple"):
        targets = [_target_ip(t) for t in str(q.get("target", "")).split(",")]
        if ip not in targets:
            continue
        if str(q.get("comment", "")).startswith(TAG):
            mine = q
        else:
            others.append(q)
    return mine, others


def _lan_check(api, ip: str) -> str | None:
    """Pesan error kalau IP tidak boleh dibatasi; None kalau aman."""
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return f"'{ip}' bukan alamat IP yang valid."
    if addr.version != 4 or not addr.is_private:
        return f"{ip} bukan IP jaringan lokal."
    in_lan = False
    for r in routeros._rows(api, "ip", "address"):
        try:
            iface = ipaddress.ip_interface(str(r.get("address")))
        except ValueError:
            continue
        if iface.ip == addr:
            return f"{ip} adalah IP router sendiri — tidak boleh dibatasi."
        if addr in iface.network and iface.network.prefixlen < 31:
            in_lan = True
    return None if in_lan else f"{ip} tidak berada di jaringan LAN router."


def _fasttrack_on(api) -> bool:
    try:
        return any(r.get("action") == "fasttrack-connection" and not routeros._bool(r.get("disabled"))
                   for r in routeros._rows(api, "ip", "firewall", "filter"))
    except Exception:
        return False


def _fmt_limit(max_limit) -> str:
    parts = str(max_limit or "").split("/")
    if len(parts) != 2:
        return str(max_limit)
    up, down = (routeros._num(p) or 0 for p in parts)
    return "tidak dibatasi" if not up and not down else f"↑{_fmt_rate(up)} ↓{_fmt_rate(down)}"


# ── eksekusi di router ─────────────────────────────────────────────────────
def _apply(p: dict) -> str:
    api = _connect_bw()
    try:
        err = _lan_check(api, p["ip"])
        if err:
            return "❌ " + err
        mine, others = _queues_for(api, p["ip"])
        qpath = api.path("queue", "simple")
        if p["action"] == "batas":
            if others:
                return (f"❌ Dibatalkan: sudah ada queue manual \"{others[0].get('name')}\" untuk {p['ip']}. "
                        "Ubah lewat Winbox supaya tidak bentrok.")
            limit = f"{p['up']}/{p['down']}"
            if mine:
                qpath.update(**{".id": mine[".id"], "max-limit": limit, "disabled": False})
            else:
                kw = {"name": f"WA-BW {p['ip']}", "target": f"{p['ip']}/32", "max-limit": limit,
                      "comment": f"{TAG} {p['name']}"[:200]}
                first = next(iter(routeros._rows(api, "queue", "simple")), None)
                if first:  # taruh paling atas supaya tidak tertutup queue lain
                    kw["place-before"] = first[".id"]
                qpath.add(**kw)
            return (f"✅ Batas bandwidth *{p['name']}* ({p['ip']}) sekarang: "
                    f"↑{_fmt_rate(p['up'])} ↓{_fmt_rate(p['down'])}")
        if p["action"] == "hapus":
            if not mine:
                return f"ℹ️ Tidak ada batas buatan bot untuk {p['ip']} (sudah terhapus)."
            qpath.remove(mine[".id"])
            return f"✅ Batas bandwidth *{p['name']}* ({p['ip']}) dihapus — kembali tanpa batas dari bot."
        return "❌ Aksi tidak dikenal."
    finally:
        try:
            api.close()
        except Exception:
            pass


def _list() -> str:
    api = _connect_bw()
    try:
        rows = [q for q in routeros._rows(api, "queue", "simple") if str(q.get("comment", "")).startswith(TAG)]
    finally:
        try:
            api.close()
        except Exception:
            pass
    if not rows:
        return "ℹ️ Belum ada batas bandwidth buatan bot."
    lines = ["📋 *Batas bandwidth buatan bot:*"]
    for q in rows:
        name = str(q.get("comment", ""))[len(TAG):].strip() or "-"
        status = " (nonaktif)" if routeros._bool(q.get("disabled")) else ""
        lines.append(f"• {name} — {_target_ip(q.get('target'))}: {_fmt_limit(q.get('max-limit'))}{status}")
    return "\n".join(lines)


def _prepare(action: str, ip: str, up: int = 0, down: int = 0) -> tuple[dict | None, str]:
    """Cek perintah di router (read) & susun ringkasan konfirmasi."""
    api = _connect_bw()
    try:
        err = _lan_check(api, ip)
        if err:
            return None, "❌ " + err
        names = routeros.device_names(api)
        name = names.get(ip, {}).get("name", "perangkat tanpa nama")
        mine, others = _queues_for(api, ip)
        if action == "batas" and others:
            return None, (f"❌ Sudah ada queue manual \"{others[0].get('name')}\" untuk {ip}. "
                          "Bot tidak mengubah queue buatan Anda — ubah lewat Winbox.")
        if action == "hapus" and not mine:
            return None, f"ℹ️ Tidak ada batas buatan bot untuk {ip}."
        fasttrack = action == "batas" and _fasttrack_on(api)
    finally:
        try:
            api.close()
        except Exception:
            pass
    before = _fmt_limit(mine.get("max-limit")) if mine else "tidak dibatasi"
    p = {"action": action, "ip": ip, "up": up, "down": down, "name": name,
         "code": f"{secrets.randbelow(9000) + 1000}", "expires": time.time() + config.BW_CONFIRM_SEC}
    lines = ["⚠️ *Konfirmasi atur bandwidth*", f"Perangkat: *{name}* ({ip})", f"Sekarang: {before}"]
    if action == "batas":
        lines.append(f"Menjadi: *↑{_fmt_rate(up)} ↓{_fmt_rate(down)}*")
    else:
        lines.append("Menjadi: *batas dihapus*")
    if fasttrack:
        lines.append("⚠️ FastTrack di router masih aktif, jadi sebagian trafik bisa melewati batas ini. "
                     "Lihat panduan di MIKROTIK.md.")
    lines.append(f"\nBalas *ya {p['code']}* dalam {config.BW_CONFIRM_SEC // 60} menit untuk menjalankan, atau *batal*.")
    return p, "\n".join(lines)


# ── tawaran pembatasan dari agent (bandwidth penuh / kuota lewat) ──────────
def offer(ip: str, reason: str, cooldown_min: int = 60) -> str | None:
    """Siapkan tawaran membatasi `ip`. Kembalikan teks untuk dikirim ke pemilik, atau None.
    Tidak mengubah apa pun: baru dijalankan kalau pemilik membalas "ya KODE" dari nomor yang diizinkan."""
    if not (config.BW_OFFER and config.BW_ENABLED and config.BW_PASSWORD and config.BW_ALLOWED):
        return None
    now = time.time()
    if now - _offered.get(ip, 0) < cooldown_min * 60:
        return None
    up_s, _, down_s = (config.BW_OFFER_RATE or "").partition("/")
    up, down = parse_rate(up_s), parse_rate(down_s or up_s)
    if not up or not down:
        log.warning(f"MIKROTIK_BW_OFFER_RATE tidak valid: {config.BW_OFFER_RATE!r}")
        return None
    try:
        p, text = _prepare("batas", ip, up, down)
    except Exception as e:
        log.warning(f"Tawaran batas {ip} gagal disiapkan: {e}")
        return None
    if p is None:
        return None  # mis. sudah ada queue manual
    for code, o in list(_offers.items()):
        if o["ip"] == ip or now > o["expires"]:
            _offers.pop(code, None)
    p["expires"] = now + config.BW_OFFER_MIN * 60
    _offers[p["code"]] = p
    _offered[ip] = now
    audit("agent", f"TAWARAN batas {ip} up={up} down={down} ({reason})")
    text = text.replace("⚠️ *Konfirmasi atur bandwidth*", f"💡 *Saran pembatasan*\n{reason}")
    text = re.sub(r"dalam \d+ menit", f"dalam {config.BW_OFFER_MIN} menit", text)
    return text + "\nKalau diabaikan, tidak ada yang berubah."


def _take_offer(m, from_ids, channel) -> str | None:
    """Balasan 'ya KODE' / 'batal KODE' untuk tawaran agent."""
    code = m.group(2)
    o = _offers.get(code or "")
    if not o or channel != "dm" or not _allowed(from_ids):
        return None
    sender = _sender_key(from_ids)
    _offers.pop(code, None)
    if time.time() > o["expires"]:
        return "⌛ Tawaran sudah kedaluwarsa. Tidak ada yang diubah."
    if m.group(1).lower() == "batal":
        audit(sender, f"TAWARAN DITOLAK {o['ip']}")
        return "👍 Tawaran dibatalkan. Tidak ada yang diubah."
    try:
        result = _apply(o)
    except Exception as e:
        result = f"❌ Gagal mengubah router: {type(e).__name__}: {str(e)[:150]}"
    audit(sender, f"TAWARAN DITERIMA {o['action']} {o['ip']} up={o['up']} down={o['down']} → {result}")
    return result


# ── pintu masuk ─────────────────────────────────────────────────────────────
def handle(text: str, from_ids=None, channel: str = "dm") -> str | None:
    """Kembalikan balasan, atau None kalau pesan BUKAN urusan modul ini."""
    global _locked_until
    msg = (text or "").strip()
    sender = _sender_key(from_ids)

    # 1) balasan konfirmasi — hanya berlaku kalau memang ada perintah yang menunggu
    m = re.fullmatch(r"(ya|batal)(?:\s+(\d{4}))?", msg, re.IGNORECASE)
    if m and m.group(2) and m.group(2) in _offers and not (sender in _pending and _pending[sender]["code"] == m.group(2)):
        r = _take_offer(m, from_ids, channel)
        if r is not None:
            return r
    if m and sender in _pending:
        p = _pending[sender]
        if time.time() > p["expires"]:
            _pending.pop(sender, None)
            return "⌛ Kode konfirmasi sudah kedaluwarsa. Kirim ulang perintah #bw."
        if m.group(1).lower() == "batal":
            _pending.pop(sender, None)
            audit(sender, f"BATAL {p['action']} {p['ip']}")
            return "👍 Dibatalkan. Tidak ada yang diubah."
        if not m.group(2) or not hmac.compare_digest(m.group(2), p["code"]):
            return f"❌ Kode salah. Balas *ya {'X' * 4}* sesuai kode di pesan konfirmasi, atau *batal*."
        _pending.pop(sender, None)
        try:
            result = _apply(p)
        except Exception as e:
            result = f"❌ Gagal mengubah router: {type(e).__name__}: {str(e)[:150]}"
        audit(sender, f"{p['action']} {p['ip']} up={p['up']} down={p['down']} → {result}")
        return result

    # 2) bukan perintah #bw → bukan urusan modul ini (tidak pernah dieksekusi)
    if not PREFIX_RE.match(msg):
        return None

    if channel != "dm":
        return "🚫 Perintah #bw hanya diterima lewat chat pribadi ke bot, bukan grup."
    if not (config.BW_ENABLED and config.BW_PIN and config.BW_PASSWORD):
        return "ℹ️ Fitur atur bandwidth belum diaktifkan (jalankan PASANG_ATUR_BANDWIDTH.bat di PC)."
    if not _allowed(from_ids):
        audit(sender, "DITOLAK (nomor tidak diizinkan)")
        return "🚫 Nomor ini tidak diizinkan mengatur bandwidth."
    now = time.time()
    if now < _locked_until:
        return f"🔒 Fitur terkunci karena PIN salah berulang. Coba lagi {int((_locked_until - now) // 60) + 1} menit lagi."

    parts = PREFIX_RE.sub("", msg, count=1).split()
    if not parts:
        return HELP
    pin, rest = parts[0], parts[1:]
    if not hmac.compare_digest(pin, config.BW_PIN):
        _fails[:] = [t for t in _fails if now - t < config.BW_LOCK_MIN * 60] + [now]
        audit(sender, "PIN SALAH")
        if len(_fails) >= config.BW_MAX_PIN_FAIL:
            _locked_until = now + config.BW_LOCK_MIN * 60
            _fails.clear()
            audit(sender, f"TERKUNCI {config.BW_LOCK_MIN} menit")
            return f"🔒 PIN salah {config.BW_MAX_PIN_FAIL}x. Fitur atur bandwidth dikunci {config.BW_LOCK_MIN} menit."
        return f"❌ PIN salah (sisa {config.BW_MAX_PIN_FAIL - len(_fails)} percobaan)."

    try:
        if rest and rest[0].lower() == "daftar" and len(rest) == 1:
            return _list()
        if len(rest) == 3 and rest[0].lower() == "batas":
            ip, rate = rest[1], rest[2]
            if "/" in rate:
                up_s, down_s = rate.split("/", 1)
            else:
                up_s = down_s = rate
            up, down = parse_rate(up_s), parse_rate(down_s)
            if up is None or down is None:
                return (f"❌ Kecepatan '{rate}' tidak valid. Contoh: 2M/5M. "
                        f"Rentang yang diizinkan {config.BW_MIN_KBPS}k – {config.BW_MAX_MBPS}M.")
            p, reply = _prepare("batas", ip, up, down)
        elif len(rest) == 2 and rest[0].lower() == "hapus":
            p, reply = _prepare("hapus", rest[1])
        else:
            return HELP
    except Exception as e:
        return f"❌ Gagal membaca router: {type(e).__name__}: {str(e)[:150]}"

    if p:
        _pending[sender] = p
        audit(sender, f"MINTA {p['action']} {p['ip']} up={p['up']} down={p['down']} (menunggu konfirmasi)")
    return reply


def self_test() -> tuple[bool, str]:
    """Uji user bw-control: baca queue, lalu tambah & hapus queue NONAKTIF sementara (tanpa efek)."""
    if not (config.BW_PASSWORD and config.BW_PIN):
        return False, "MIKROTIK_BW_PASSWORD / MIKROTIK_BW_PIN belum diisi di file env."
    try:
        api = _connect_bw()
    except Exception as e:
        return False, f"Login user {config.BW_USER} gagal: {type(e).__name__}: {e}"
    try:
        rows = routeros._rows(api, "queue", "simple")
        addrs = routeros._rows(api, "ip", "address")
        ip = str(addrs[0].get("address", "")).split("/")[0] if addrs else "192.168.88.1"
        qpath = api.path("queue", "simple")
        qpath.add(name="WA-BW tes-izin", target=f"{ip}/32", **{"max-limit": "1000000/1000000"},
                  disabled=True, comment=f"{TAG} tes izin (otomatis dihapus)")
        for q in routeros._rows(api, "queue", "simple"):
            if q.get("name") == "WA-BW tes-izin":
                qpath.remove(q[".id"])
        ft = _fasttrack_on(api)
    except Exception as e:
        return False, f"User {config.BW_USER} bisa login tapi tidak bisa mengubah queue: {type(e).__name__}: {e}"
    finally:
        try:
            api.close()
        except Exception:
            pass
    msg = f"User {config.BW_USER} OK (bisa membaca {len(rows)} queue & mengatur queue)."
    if ft:
        msg += " PERHATIAN: FastTrack aktif - batas bandwidth bisa tidak berlaku untuk sebagian trafik."
    return True, msg
