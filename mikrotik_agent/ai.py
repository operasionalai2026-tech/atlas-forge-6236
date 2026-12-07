"""Analisis AI dengan Claude: diagnosis saat ada masalah + narasi laporan harian.

AI hanya MEMBACA data snapshot dan memberi saran; tidak pernah menjalankan
perintah di router. Kalau AI gagal/dimatikan, agent tetap kirim alert
berbasis aturan (tanpa analisis).
"""
from __future__ import annotations
import json
import logging

from . import config

log = logging.getLogger("mikrotik_agent")

SYSTEM_PROMPT = """Kamu adalah asisten network engineer yang memantau router MikroTik (RouterOS) \
untuk sebuah usaha kecil di Indonesia. Kamu menerima snapshot kondisi router (JSON) dan \
daftar masalah yang terdeteksi oleh aturan otomatis.

Tugasmu:
- Jelaskan dalam bahasa Indonesia yang mudah dipahami orang non-teknis: apa yang terjadi, \
dampaknya ke pengguna, dan kemungkinan penyebab paling masuk akal berdasarkan DATA yang ada \
(hubungkan antar gejala, mis. CPU tinggi + bandwidth penuh, atau interface WAN down + ping putus).
- Beri 2-4 langkah pengecekan/perbaikan berurutan, mulai dari yang paling mudah \
(cek kabel/lampu modem, restart modem ISP, dsb). Boleh sertakan perintah RouterOS untuk \
MENGECEK (print/monitor/ping/torch). Kalau menyarankan perintah yang MENGUBAH konfigurasi, \
tandai jelas dengan "⚠️ ubah konfigurasi" dan jangan sarankan reset/hapus konfigurasi.
- Jangan mengarang data yang tidak ada di snapshot. Kalau datanya kurang untuk menyimpulkan, katakan.

Format: pesan WhatsApp. Pakai *tebal* untuk penekanan, tanpa heading markdown, tanpa tabel. \
Maksimal sekitar 12 baris. Jangan ulangi daftar alert mentah — langsung ke analisis."""

REPORT_PROMPT = """Buat ringkasan kesehatan jaringan 24 jam terakhir dari data berikut, untuk \
dikirim ke pemilik usaha lewat WhatsApp. Sebutkan: kondisi umum (sehat/ada gangguan), insiden \
penting & durasinya, pemakaian bandwidth yang menonjol, dan 1-3 rekomendasi kalau ada pola yang \
perlu ditindaklanjuti (mis. gangguan berulang di jam tertentu, CPU sering tinggi). Kalau semua \
normal, cukup singkat. Maksimal 12 baris."""


def _compact_snapshot(snap: dict, metrics: dict) -> dict:
    """Ringkas snapshot supaya prompt hemat token (buang log mentah & counter)."""
    out = {k: snap.get(k) for k in ("time", "identity", "resource", "health", "ping",
                                     "netwatch", "default_routes", "dhcp") if snap.get(k) is not None}
    if snap.get("interfaces") is not None:
        out["interfaces"] = [
            {k: v for k, v in it.items() if k not in ("rx_byte", "tx_byte") and v not in (None, "")}
            for it in snap["interfaces"] if not it.get("disabled")
        ]
    if snap.get("logs"):
        out["recent_login_failures"] = [e["message"] for e in snap["logs"]["fails"][-10:]]
    if metrics.get("rates"):
        out["traffic_rate_bps"] = metrics["rates"]
    if metrics.get("top_devices"):
        out["top_devices_now"] = metrics["top_devices"]
    if snap.get("errors"):
        out["collect_errors"] = snap["errors"]
    if snap.get("unreachable"):
        out["unreachable"] = snap["unreachable"]
    return out


def _ask(system: str, user_content: str) -> str | None:
    if not config.AI_ENABLED:
        return None
    try:
        import anthropic
    except ImportError:
        log.warning("Paket `anthropic` belum terpasang (pip install -r requirements.txt) — analisis AI dilewati.")
        return None

    try:
        # kredensial dari ANTHROPIC_API_KEY (file env). Timeout & retry dibuat pendek
        # supaya polling berikutnya tidak tertahan kalau API lambat.
        client = anthropic.Anthropic(timeout=90.0, max_retries=1)
        response = client.beta.messages.create(
            model=config.AI_MODEL,
            max_tokens=16000,
            system=system,
            output_config={"effort": config.AI_EFFORT},
            # kalau model utama menolak (filter keamanan), API otomatis coba model cadangan
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            messages=[{"role": "user", "content": user_content}],
        )
    except anthropic.AuthenticationError:
        log.warning("ANTHROPIC_API_KEY tidak valid / belum diisi — analisis AI dilewati.")
        return None
    except anthropic.RateLimitError:
        log.warning("Claude API kena rate limit — analisis AI dilewati kali ini.")
        return None
    except anthropic.APIStatusError as e:
        log.warning(f"Claude API error {e.status_code}: {e.message}")
        return None
    except anthropic.APIConnectionError:
        log.warning("Tidak bisa terhubung ke Claude API (internet putus?) — analisis AI dilewati.")
        return None
    except Exception as e:  # mis. kredensial tidak ditemukan sama sekali
        log.warning(f"Analisis AI gagal ({type(e).__name__}: {str(e)[:150]}). "
                    "Isi ANTHROPIC_API_KEY di file `env`, atau matikan dengan MIKROTIK_AI=0.")
        return None

    if response.stop_reason == "refusal":
        log.warning("Claude menolak permintaan analisis — kirim alert tanpa analisis.")
        return None
    text = "\n".join(b.text for b in response.content if b.type == "text").strip()
    return text or None


def diagnose(new_issues: dict, active_issues: dict, snap: dict, metrics: dict, history: list) -> str | None:
    payload = {
        "masalah_baru": [v["msg"] for v in new_issues.values()],
        "masalah_aktif_lainnya": [v["msg"] for k, v in active_issues.items() if k not in new_issues],
        "riwayat_insiden_terakhir": history[-10:],
        "snapshot": _compact_snapshot(snap, metrics),
    }
    return _ask(SYSTEM_PROMPT, "Analisis kondisi router berikut:\n```json\n"
                + json.dumps(payload, ensure_ascii=False, default=str) + "\n```")


def daily_report(summary: dict) -> str | None:
    return _ask(SYSTEM_PROMPT, REPORT_PROMPT + "\n```json\n"
                + json.dumps(summary, ensure_ascii=False, default=str) + "\n```")


# ═══════════════════════════════════════════════════════════════════════════
#  Tanya-jawab bebas (dipakai bot WhatsApp): Claude memanggil alat BACA router
# ═══════════════════════════════════════════════════════════════════════════
ASK_SYSTEM = """Kamu asisten jaringan untuk router MikroTik milik sebuah usaha kecil di Indonesia. \
Pengguna bertanya lewat WhatsApp, biasanya orang non-teknis.

- Selalu cek data nyata dengan alat yang tersedia sebelum menjawab; jangan menebak angka.
- Alatmu hanya bisa MEMBACA. Kamu tidak bisa mengubah konfigurasi, memblokir perangkat, atau \
me-restart router. Kalau diminta, jelaskan itu, lalu beri perintah RouterOS yang bisa dijalankan \
manual di Winbox Terminal, ditandai "⚠️ ubah konfigurasi", dan jangan pernah menyarankan reset \
atau hapus konfigurasi.
- Untuk "internet lambat": cek status (ping, CPU, interface), lalu pemakai bandwidth terbesar.
- Jawab dalam bahasa Indonesia sederhana, format WhatsApp (*tebal*, tanpa heading/tabel markdown), \
maksimal sekitar 15 baris. Sebut nama perangkat (bukan cuma IP) kalau ada."""


def run_agent(question: str, tool_funcs: list) -> str | None:
    """Jalankan Claude dengan alat (fungsi Python biasa ber-docstring). None kalau AI tidak tersedia."""
    if not config.AI_ENABLED:
        return None
    try:
        import anthropic
        from anthropic import beta_tool
    except ImportError:
        log.warning("Paket `anthropic` belum terpasang — tanya-jawab AI tidak tersedia.")
        return None
    try:
        client = anthropic.Anthropic(timeout=120.0, max_retries=1)
        runner = client.beta.messages.tool_runner(
            model=config.AI_MODEL,
            max_tokens=16000,
            max_iterations=8,
            system=ASK_SYSTEM,
            output_config={"effort": config.AI_EFFORT},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            tools=[beta_tool(f) for f in tool_funcs],
            messages=[{"role": "user", "content": question}],
        )
        final = runner.until_done()
    except anthropic.AuthenticationError:
        log.warning("ANTHROPIC_API_KEY tidak valid / belum diisi — tanya-jawab AI dilewati.")
        return None
    except anthropic.RateLimitError:
        log.warning("Claude API kena rate limit.")
        return None
    except anthropic.APIStatusError as e:
        log.warning(f"Claude API error {e.status_code}: {e.message}")
        return None
    except anthropic.APIConnectionError:
        log.warning("Tidak bisa terhubung ke Claude API.")
        return None
    except Exception as e:
        log.warning(f"Tanya-jawab AI gagal ({type(e).__name__}: {str(e)[:150]}).")
        return None
    if final.stop_reason == "refusal":
        return None
    text = "\n".join(b.text for b in final.content if b.type == "text").strip()
    return text or None
