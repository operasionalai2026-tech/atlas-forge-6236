"""Konfigurasi agent MikroTik — dibaca dari file `env` / `.env` (sama seperti bvr_sync)."""
from __future__ import annotations
import os
from dotenv import load_dotenv

_HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
load_dotenv(os.path.join(_HERE, "env"))
load_dotenv(os.path.join(_HERE, ".env"), override=True)


def _get(key: str, default: str | None = None) -> str | None:
    val = os.getenv(key, default)
    return val.strip() if isinstance(val, str) else val


def _int(key: str, default: int) -> int:
    try:
        return int(_get(key) or default)
    except (TypeError, ValueError):
        return default


def _float(key: str, default: float) -> float:
    try:
        return float(_get(key) or default)
    except (TypeError, ValueError):
        return default


def _list(key: str, default: str = "") -> list[str]:
    return [x.strip() for x in (_get(key, default) or "").split(",") if x.strip()]


def _bool(key: str, default: bool) -> bool:
    val = (_get(key) or "").lower()
    if not val:
        return default
    return val in ("1", "true", "yes", "on", "ya")


# ── Koneksi router ──────────────────────────────────────────────────────────
HOST       = _get("MIKROTIK_HOST", "192.168.88.1")
PORT       = _int("MIKROTIK_PORT", 8728)          # 8729 kalau pakai api-ssl
USER       = _get("MIKROTIK_USER", "ai-monitor")
PASSWORD   = _get("MIKROTIK_PASSWORD", "")
USE_SSL    = _bool("MIKROTIK_SSL", False)          # True → api-ssl (port 8729)
TIMEOUT    = _float("MIKROTIK_TIMEOUT", 10)
LEGACY_LOGIN = _bool("MIKROTIK_LEGACY_LOGIN", False)  # RouterOS < 6.43
ROUTER_NAME = _get("MIKROTIK_NAME", "")            # label di pesan; kosong = identity router

# ── Jadwal ──────────────────────────────────────────────────────────────────
INTERVAL_SEC    = _int("MIKROTIK_INTERVAL", 60)       # jeda antar polling (mode --loop)
CONFIRM_POLLS   = _int("MIKROTIK_CONFIRM_POLLS", 2)   # masalah harus muncul N polling berturut2
REMIND_MIN      = _int("MIKROTIK_REMIND_MIN", 60)     # ingatkan ulang tiap N menit kalau belum pulih
REPORT_TIME     = _get("MIKROTIK_REPORT_TIME", "07:00")  # laporan harian di mode --loop; kosong = mati
# Laporan per jam ke nomor FONNTE_TARGET, 1x di tiap jadwal. Format: "HH:MM" atau rentang jam "HH-HH"
# (tiap jam tepat). Contoh: "00-23" = tiap jam 24 jam, "08-21" = tiap jam 08:00..21:00,
# "12:00,17:00" = dua kali sehari. Kosongkan untuk mematikan.
STATUS_TIMES    = _list("MIKROTIK_STATUS_TIMES", "00-23")
STATUS_TO_GROUP = _bool("MIKROTIK_STATUS_GROUP", False)  # laporan per jam juga ke grup gangguan?
# Laporan tutup operasional ke grup gangguan (MIKROTIK_WA_ALERT_GROUP). Kosongkan untuk mematikan.
CLOSING_TIME    = _get("MIKROTIK_CLOSING_TIME", "21:00")
TOP_N           = _int("MIKROTIK_TOP_N", 10)              # jumlah peringkat pemakai terbanyak

# ── Ping WAN (dijalankan DARI router) ──────────────────────────────────────
PING_TARGETS    = _list("MIKROTIK_PING_TARGETS", "8.8.8.8,1.1.1.1")
PING_COUNT      = _int("MIKROTIK_PING_COUNT", 4)
PING_LOSS_PCT   = _int("MIKROTIK_PING_LOSS_PCT", 50)      # alert kalau loss >= N%
PING_RTT_MS     = _int("MIKROTIK_PING_RTT_MS", 150)       # alert kalau rata2 RTT >= N ms

# ── Ambang batas ───────────────────────────────────────────────────────────
CPU_PCT         = _int("MIKROTIK_CPU_PCT", 85)
MEM_FREE_PCT    = _int("MIKROTIK_MEM_FREE_PCT", 10)
DISK_FREE_PCT   = _int("MIKROTIK_DISK_FREE_PCT", 5)
TEMP_C          = _int("MIKROTIK_TEMP_C", 70)
LOGIN_FAIL_MAX  = _int("MIKROTIK_LOGIN_FAIL_MAX", 5)      # login gagal per polling

# Interface yang WAJIB up. Kosong = otomatis: interface yang pernah terlihat up.
# Keamanan & kontrol pemakaian
NEW_DEVICE_ALERT = _bool("MIKROTIK_NEW_DEVICE_ALERT", True)  # alert perangkat baru pertama kali masuk
CONFIG_CHANGE_ALERT = _bool("MIKROTIK_CONFIG_CHANGE_ALERT", True)  # alert pengaturan router diubah
QUOTA_GB = _float("MIKROTIK_QUOTA_GB", 10)                 # alert bila 1 perangkat > N GB/hari (0 = mati)
BW_OFFER = _bool("MIKROTIK_BW_OFFER", True)                # tawarkan pembatasan (butuh balasan ya KODE)
BW_OFFER_RATE = _get("MIKROTIK_BW_OFFER_RATE", "2M/5M")    # batas yang ditawarkan (upload/download)
BW_OFFER_MIN = _int("MIKROTIK_BW_OFFER_MIN", 10)           # tawaran berlaku N menit
BW_OFFER_SHARE_PCT = _int("MIKROTIK_BW_OFFER_SHARE", 40)   # tawarkan bila 1 perangkat makan >= N% WAN
# Backup konfigurasi harian lewat SSH (user ai-monitor, hanya baca) → folder backups/
BACKUP_TIME = _get("MIKROTIK_BACKUP_TIME", "")             # mis. "12:00"; kosong = mati
BACKUP_KEEP = _int("MIKROTIK_BACKUP_KEEP", 60)             # simpan N file terakhir
SSH_PORT = _int("MIKROTIK_SSH_PORT", 22)
BACKUP_DIR = os.path.join(_HERE, "backups")
# Laporan bulanan ISP: dikirim tgl 1 jam ini (atau saat agent menyala setelahnya)
MONTHLY_TIME = _get("MIKROTIK_MONTHLY_TIME", "08:00")       # kosong = mati

# Perangkat lain yang dipantau hidup/matinya lewat ping DARI router (AP TP-Link, switch, server, CCTV...).
# Format: Nama=IP;Nama lain=IP   contoh: BVR LT 1=192.168.3.5;BVR LT 2=192.168.3.6
def _devices() -> dict[str, str]:
    out: dict[str, str] = {}
    for part in (_get("MIKROTIK_DEVICES") or "").split(";"):
        name, sep, ip = part.rpartition("=")
        if sep and name.strip() and ip.strip():
            out[name.strip()] = ip.strip()
    return out


DEVICES = _devices()

WATCH_INTERFACES = _list("MIKROTIK_WATCH_INTERFACES")
# Interface yang diabaikan (mis. port kosong yang kadang dicolok).
IGNORE_INTERFACES = _list("MIKROTIK_IGNORE_INTERFACES")
# Interface WAN + kapasitas (Mbps) untuk alert utilisasi. Format: ether1:100,pppoe-out1:50
WAN_CAPACITY = {}
for _item in _list("MIKROTIK_WAN_CAPACITY"):
    if ":" in _item:
        _n, _c = _item.rsplit(":", 1)
        try:
            WAN_CAPACITY[_n.strip()] = float(_c)
        except ValueError:
            pass
WAN_UTIL_PCT    = _int("MIKROTIK_WAN_UTIL_PCT", 90)
CHECK_DEFAULT_ROUTE = _bool("MIKROTIK_CHECK_DEFAULT_ROUTE", True)

# ── Pemakaian bandwidth per perangkat ──────────────────────────────────────
TOP_INTERVAL_MIN = _int("MIKROTIK_TOP_INTERVAL", 5)   # sampel tabel koneksi tiap N menit (0 = mati)

# ── Tanya-jawab lewat WhatsApp (server lokal untuk whatsapp/bot.js) ────────
ASK_PORT = _int("MIKROTIK_ASK_PORT", 4002)            # 0 = mati

# ── Pengatur bandwidth lewat WhatsApp (perintah #bw) ───────────────────────
# Mati kalau BW_ENABLED=0 atau PIN/kredensial kosong. Pakai user router TERPISAH
# (grup bw-control: read,write,api) yang hanya boleh login dari PC monitor.
BW_ENABLED  = _bool("MIKROTIK_BW_ENABLED", False)
BW_USER     = _get("MIKROTIK_BW_USER", "bw-control")
BW_PASSWORD = _get("MIKROTIK_BW_PASSWORD", "")
BW_PIN      = _get("MIKROTIK_BW_PIN", "")
# nomor yang boleh mengatur bandwidth (default: sama dgn penerima alert)
# Grup WhatsApp yang ikut menerima info gangguan (dikirim lewat bot WhatsApp lokal).
# Level: "kritis" = hanya gangguan besar (internet/router/link utama mati) + kabar pulihnya;
#        "semua"  = juga peringatan (CPU tinggi, ping jelek, bandwidth penuh, dll).
ALERT_GROUP = os.getenv("MIKROTIK_WA_ALERT_GROUP", "").strip()
ALERT_GROUP_LEVEL = (os.getenv("MIKROTIK_WA_ALERT_GROUP_LEVEL", "kritis").strip().lower() or "kritis")

BW_ALLOWED  = [n.replace("+", "").replace("-", "").replace(" ", "")
               for n in (_list("MIKROTIK_BW_ALLOWED") or _list("MIKROTIK_WA_ALLOWED") or _list("FONNTE_TARGET"))]
BW_ALLOWED  = ["62" + n[1:] if n.startswith("0") else n for n in BW_ALLOWED]
BW_MIN_KBPS = _int("MIKROTIK_BW_MIN_KBPS", 64)         # batas terendah yang boleh diset
BW_MAX_MBPS = _int("MIKROTIK_BW_MAX_MBPS", 1000)       # batas tertinggi yang boleh diset
BW_CONFIRM_SEC = _int("MIKROTIK_BW_CONFIRM_SEC", 120)   # waktu untuk membalas kode konfirmasi
BW_MAX_PIN_FAIL = _int("MIKROTIK_BW_MAX_PIN_FAIL", 3)   # PIN salah N kali → fitur terkunci
BW_LOCK_MIN = _int("MIKROTIK_BW_LOCK_MIN", 30)

# ── AI (Claude) ────────────────────────────────────────────────────────────
AI_ENABLED  = _bool("MIKROTIK_AI", True)
AI_MODEL    = _get("MIKROTIK_AI_MODEL", "claude-opus-5-5")
AI_EFFORT   = _get("MIKROTIK_AI_EFFORT", "medium")   # low | medium | high

# ── File ───────────────────────────────────────────────────────────────────
LOG_DIR    = os.path.join(_HERE, "logs")
STATE_FILE = _get("MIKROTIK_STATE_FILE", os.path.join(LOG_DIR, "mikrotik_state.json"))


def validate() -> list[str]:
    missing = []
    if not HOST:
        missing.append("MIKROTIK_HOST")
    if not USER:
        missing.append("MIKROTIK_USER")
    if not PASSWORD:
        missing.append("MIKROTIK_PASSWORD")
    return missing
