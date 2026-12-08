"""Backup konfigurasi router harian (teks /export) lewat SSH, plus ringkasan perubahannya.

- Login sebagai user agent (ai-monitor) yang HANYA BACA; grupnya perlu policy "ssh".
- /export tanpa show-sensitive → password/secret TIDAK ikut tersimpan (aman disimpan di PC).
- File disimpan di folder backups/ (router-YYYY-MM-DD_HHMM.rsc), N file terakhir dipertahankan.
- Kalau isinya berbeda dari backup sebelumnya → WhatsApp ringkasan baris yang berubah.
- Kunci SSH router disimpan saat pertama kali tersambung; kalau kemudian berubah, koneksi ditolak
  (mencegah penyadapan).

Untuk memulihkan: buka Winbox → Files → upload file .rsc → Terminal: /import file-name=router-xxx.rsc
(isi ulang password user/PPPoE/WiFi secara manual karena tidak ikut di-backup).
"""
from __future__ import annotations
import difflib
import glob
import logging
import os
import time
from datetime import datetime

from . import config

log = logging.getLogger("mikrotik_agent")


def _host_key_file() -> str:
    return os.path.join(config.LOG_DIR, "router_ssh_host_key")


def export_config() -> str:
    import paramiko  # dipasang lewat requirements.txt

    client = paramiko.SSHClient()
    kh = _host_key_file()
    first = not os.path.exists(kh)
    if first:
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    else:
        client.load_host_keys(kh)
        client.set_missing_host_key_policy(paramiko.RejectPolicy())
    client.connect(config.HOST, port=config.SSH_PORT, username=config.USER, password=config.PASSWORD,
                   timeout=20, banner_timeout=20, auth_timeout=20, look_for_keys=False, allow_agent=False)
    try:
        if first:
            os.makedirs(config.LOG_DIR, exist_ok=True)
            client.save_host_keys(kh)
        _, stdout, stderr = client.exec_command("/export", timeout=180)
        out = stdout.read().decode("utf-8", "replace").replace("\r\n", "\n")
        err = stderr.read().decode("utf-8", "replace").strip()
    finally:
        client.close()
    low = out.lower()
    if not out.strip() or "not enough permissions" in low or "bad command" in low:
        raise RuntimeError((err or out.strip() or "hasil /export kosong")[:200])
    return out


def _body(text: str) -> list[str]:
    """Isi tanpa baris komentar tanggal/serial (supaya backup yang sama dianggap sama)."""
    return [ln for ln in text.splitlines() if ln.strip() and not ln.startswith("#")]


def _files() -> list[str]:
    return sorted(glob.glob(os.path.join(config.BACKUP_DIR, "router-*.rsc")))


def run_backup() -> tuple[bool, str]:
    """Ambil backup sekarang. Kembalikan (berhasil, ringkasan)."""
    try:
        text = export_config()
    except Exception as e:
        return False, f"{type(e).__name__}: {str(e)[:200]}"
    os.makedirs(config.BACKUP_DIR, exist_ok=True)
    prev = _files()
    old = None
    if prev:
        with open(prev[-1], encoding="utf-8", errors="replace") as f:
            old = f.read()
    path = os.path.join(config.BACKUP_DIR, f"router-{datetime.now():%Y-%m-%d_%H%M}.rsc")
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    for f in _files()[:-max(1, config.BACKUP_KEEP)]:
        try:
            os.remove(f)
        except OSError:
            pass
    name = os.path.basename(path)
    if old is None:
        return True, f"💾 Backup konfigurasi router pertama tersimpan: {name}"
    diff = [d for d in difflib.unified_diff(_body(old), _body(text), lineterm="", n=0)
            if d[:1] in "+-" and not d.startswith(("+++", "---"))]
    if not diff:
        return True, ""  # tidak ada perubahan → tidak perlu WhatsApp
    add = sum(1 for d in diff if d.startswith("+"))
    rem = len(diff) - add
    lines = [f"💾 Backup konfigurasi router tersimpan: {name}",
             f"⚙️ Ada *perubahan* sejak backup sebelumnya: +{add} baris, -{rem} baris"]
    lines += [("➕ " if d.startswith("+") else "➖ ") + d[1:].strip()[:140] for d in diff[:8]]
    if len(diff) > 8:
        lines.append(f"... {len(diff) - 8} baris lain (lihat folder backups di komputer monitor)")
    return True, "\n".join(lines)


def run_if_due(state: dict, dry_run: bool = False) -> None:
    from . import agent
    try:
        hh, mm = (int(x) for x in config.BACKUP_TIME.split(":"))
    except ValueError:
        return
    now = datetime.now()
    today = now.strftime("%Y-%m-%d")
    if (now.hour, now.minute) < (hh, mm) or state.get("backup_date") == today:
        return
    if time.time() < state.get("backup_retry_at", 0):
        return
    ok, msg = run_backup()
    if ok:
        state["backup_date"] = today
        state["backup_last"] = now.isoformat(timespec="minutes")
        state.pop("backup_retry_at", None)
        log.info("Backup konfigurasi router berhasil.")
        if msg:
            agent.deliver(state, msg, dry_run)
        return
    state["backup_retry_at"] = time.time() + 3600  # coba lagi 1 jam kemudian
    log.warning(f"Backup konfigurasi gagal: {msg}")
    if state.get("backup_fail_notified") != today:
        state["backup_fail_notified"] = today
        agent.deliver(state, f"⚠️ Backup konfigurasi router GAGAL: {msg}\n"
                             "Dicoba lagi tiap jam. Jalankan AKTIFKAN_BACKUP.bat di komputer monitor untuk mengecek.",
                      dry_run)
