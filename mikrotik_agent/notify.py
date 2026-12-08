"""Kirim WhatsApp tanpa Node.js: daemon WA lokal (whatsapp/bot.js) dulu, lalu Fonnte langsung.

Dibuat terpisah dari bvr_sync.notifier supaya agent MikroTik bisa dipasang di
komputer mana pun cukup dengan Python (Node.js tidak wajib).
"""
from __future__ import annotations
import json
import logging
import os
import urllib.error
import urllib.parse
import urllib.request

log = logging.getLogger("mikrotik_agent")


def _cfg(key: str, default: str = "") -> str:
    from . import config  # memastikan file env sudah dimuat
    _ = config
    return (os.getenv(key) or default).strip()


def _local_wa(message: str, group: str | None = None) -> bool:
    group = group or _cfg("WA_GROUP_ID")
    if not group:
        return False
    url = _cfg("WA_LOCAL_URL", "http://127.0.0.1:4001") + "/send"
    try:
        req = urllib.request.Request(url, data=json.dumps({"to": group, "message": message}).encode("utf-8"),
                                     method="POST", headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status == 200
    except Exception:
        return False  # daemon tidak jalan → lanjut Fonnte


def _fonnte(message: str) -> bool:
    token, target = _cfg("FONNTE_TOKEN"), _cfg("FONNTE_TARGET")
    if not token or not target:
        return False
    url = _cfg("FONNTE_URL", "https://api.fonnte.com/send")
    body = urllib.parse.urlencode({"target": target, "message": message}).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST", headers={"Authorization": token})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            text = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        log.warning(f"Fonnte HTTP {e.code}: {e.read()[:200]!r}")
        return False
    except Exception as e:
        log.warning(f"Fonnte tidak terjangkau: {type(e).__name__}: {e}")
        return False
    try:
        ok = json.loads(text).get("status") is True
    except ValueError:
        ok = False
    if not ok:
        log.warning(f"Fonnte menolak: {text[:200]}")
    return ok


def _targets() -> list[str]:
    out = []
    for n in _cfg("FONNTE_TARGET").split(","):
        n = "".join(ch for ch in n if ch.isdigit())
        if n:
            out.append("62" + n[1:] if n.startswith("0") else n)
    return out


def _via_bot(message: str) -> bool:
    """Kirim chat pribadi DARI NOMOR BOT ke nomor penerima (FONNTE_TARGET)."""
    if _cfg("MIKROTIK_SEND_VIA_BOT", "1").lower() in ("0", "false", "no", "tidak"):
        return False
    targets = _targets()
    return bool(targets) and all(_local_wa(message, f"{n}@s.whatsapp.net") for n in targets)


def send_whatsapp(message: str) -> bool:
    # 1) lewat nomor bot (whatsapp/bot.js di PC ini) → pengirimnya nomor bot
    if _via_bot(message):
        log.info("WhatsApp terkirim dari nomor bot.")
        return True
    # 2) lama: grup WA_GROUP_ID lewat bot, 3) cadangan: Fonnte (pengirimnya device Fonnte)
    if _local_wa(message):
        log.info("WhatsApp terkirim via daemon lokal.")
        return True
    if _fonnte(message):
        log.info("WhatsApp terkirim via Fonnte.")
        return True
    if not _cfg("WA_GROUP_ID") and not (_cfg("FONNTE_TOKEN") and _cfg("FONNTE_TARGET")):
        log.warning("WhatsApp belum diatur (isi FONNTE_TOKEN + FONNTE_TARGET di file env).")
    return False


def send_group(message: str, group: str) -> bool:
    """Kirim ke grup WhatsApp lewat bot lokal (nomor bot harus anggota grup)."""
    ok = _local_wa(message, group)
    if ok:
        log.info("Info gangguan terkirim ke grup WhatsApp.")
    return ok


def send_dm_via_bot(message: str, numbers: list[str]) -> bool:
    """Kirim chat pribadi DARI NOMOR BOT (supaya balasan 'ya KODE' sampai ke bot)."""
    ok = False
    for n in numbers:
        ok = _local_wa(message, f"{n}@s.whatsapp.net") or ok
    return ok
