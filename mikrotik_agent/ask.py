"""Tanya-jawab jaringan: alat baca router + server HTTP lokal untuk bot WhatsApp.

whatsapp/bot.js meneruskan pertanyaan ke  POST http://127.0.0.1:4002/ask  {"question": "..."}
dan mengirim balik {"answer": "..."} ke WhatsApp.

Dengan API key Claude → pertanyaan bebas ("kenapa internet lambat?").
Tanpa API key → perintah dasar: status, top, ping <alamat>, cari <nama>.
"""
from __future__ import annotations
import copy
import json
import logging
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import agent, ai, bandwidth, checks, config, routeros, smart

log = logging.getLogger("mikrotik_agent")
_LOCK = threading.Lock()  # satu pertanyaan sekaligus (hemat beban router & biaya AI)


def _j(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str)


# ── alat untuk Claude (semua hanya MEMBACA) ─────────────────────────────────
def status_router() -> str:
    """Ambil kondisi router sekarang: CPU, RAM, suhu, uptime, status tiap interface, hasil ping ke internet,
    netwatch, default route, jumlah klien DHCP, plus masalah yang sedang aktif dan insiden terakhir."""
    snap = agent.take_snapshot()
    state = agent.load_state()
    issues, _ = checks.evaluate(snap, copy.deepcopy(state))
    compact = ai._compact_snapshot(snap, {})
    compact.pop("recent_login_failures", None)
    return _j({"router": compact, "masalah_terdeteksi_sekarang": [v["msg"] for v in issues.values()],
               "masalah_aktif_tercatat": [a["msg"] for a in state.get("active", {}).values()],
               "insiden_terakhir": state.get("history", [])[-5:]})


def top_pemakai_bandwidth(detik: int = 5) -> str:
    """Ukur perangkat mana yang paling banyak memakai internet SAAT INI (download/upload per perangkat).

    Args:
        detik: Lama pengukuran dalam detik (2-30). Default 5.
    """
    rows = agent.with_router(lambda api: routeros.top_devices(api, detik, 10))
    for r in rows:
        r["download"], r["upload"] = agent.fmt_rate(r["down_bps"]), agent.fmt_rate(r["up_bps"])
    return _j(rows or "Tidak ada trafik internet dari perangkat LAN selama pengukuran.")


def pemakaian_hari_ini() -> str:
    """Perkiraan total kuota internet per perangkat sejak laporan harian terakhir (biasanya sejak jam 07:00)."""
    d = agent.load_state().get("daily") or {}
    devs = sorted((d.get("devices") or {}).items(), key=lambda x: -(x[1][0] + x[1][1]))[:15]
    return _j([{"perangkat": info[2] or ip, "ip": ip, "download": agent.fmt_bytes(info[0]),
                "upload": agent.fmt_bytes(info[1])} for ip, info in devs]
              or "Belum ada data (perlu agent berjalan beberapa menit).")


def trafik_interface(detik: int = 3) -> str:
    """Laju trafik (bps) setiap port/interface router saat ini, termasuk port internet (WAN).

    Args:
        detik: Lama pengukuran dalam detik (1-15). Default 3.
    """
    rates = agent.with_router(lambda api: routeros.interface_rates(api, detik))
    for v in rates.values():
        v["rx"], v["tx"] = agent.fmt_rate(v["rx_bps"]), agent.fmt_rate(v["tx_bps"])
    return _j({"interface": rates, "kapasitas_wan_mbps": config.WAN_CAPACITY})


def ping(alamat: str, jumlah: int = 4) -> str:
    """Ping sebuah alamat (IP atau domain) DARI router, untuk cek koneksi ke internet atau perangkat LAN.

    Args:
        alamat: IP atau nama domain, contoh 8.8.8.8 atau google.com.
        jumlah: Jumlah paket (1-10). Default 4.
    """
    if not re.fullmatch(r"[A-Za-z0-9.\-:]{1,253}", alamat or ""):
        return "Alamat tidak valid."
    n = max(1, min(int(jumlah), 10))
    return _j(agent.with_router(lambda api: routeros._ping(api, alamat, n)))


def cari_perangkat(kata_kunci: str = "") -> str:
    """Cari perangkat yang terhubung (dari DHCP) berdasarkan nama, IP, atau MAC. Kosongkan untuk daftar semua.

    Args:
        kata_kunci: Sebagian nama/IP/MAC, contoh "kasir" atau "192.168.3.25".
    """
    return _j(agent.with_router(lambda api: routeros.find_devices(api, kata_kunci)))


def log_router(kata_kunci: str = "", jumlah: int = 30) -> str:
    """Baca log router terbaru, bisa difilter kata kunci (mis. "login", "pppoe", "dhcp", "error").

    Args:
        kata_kunci: Filter isi log, kosongkan untuk semua.
        jumlah: Jumlah baris terakhir (maks 100). Default 30.
    """
    return _j(agent.with_router(lambda api: routeros.recent_logs(api, kata_kunci, jumlah)))


def riwayat_gangguan(jumlah: int = 10) -> str:
    """Daftar gangguan yang tercatat oleh agent (kapan mulai, selesai, dan berapa lama).

    Args:
        jumlah: Jumlah gangguan terakhir. Default 10.
    """
    st = agent.load_state()
    return _j({"aktif": list(st.get("active", {}).values()),
               "riwayat": st.get("history", [])[-max(1, min(int(jumlah), 50)):]})


TOOLS = [status_router, top_pemakai_bandwidth, pemakaian_hari_ini, trafik_interface,
         ping, cari_perangkat, log_router, riwayat_gangguan]


def _safe(fn):
    def wrapper(*a, **kw):
        try:
            return fn(*a, **kw)
        except Exception as e:
            return f"ERROR: {type(e).__name__}: {str(e)[:200]}"
    wrapper.__name__, wrapper.__doc__ = fn.__name__, fn.__doc__
    wrapper.__annotations__ = fn.__annotations__
    wrapper.__wrapped__ = fn
    return wrapper


# ── jawaban tanpa AI ────────────────────────────────────────────────────────
HELP = """🤖 *Asisten jaringan MikroTik*
Tanya pakai bahasa sehari-hari, contoh:
• kenapa internet lemot?
• internet aman?
• siapa yang paling boros?
• pemakaian hari ini
• berapa perangkat yang konek?
• laptop budi pakai berapa? (sebut nama/IP perangkat)
• bisa buka youtube?
• tadi ada gangguan? / kemarin ada putus?
• kapan router terakhir restart? · cpu berapa?
• pakai ISP mana? · ada yang coba login? · siapa yang dibatasi?
• ada perangkat baru? · laporan bulan ini · siapa yang ubah setting router?
Perintah singkat: *status*, *top*, *kuota*, *ping <alamat>*, *cari <nama>*
• *#bw* — atur batas bandwidth (butuh PIN, ketik #bw untuk format)
Obrolan biasa yang bukan pertanyaan jaringan tidak dibalas."""


def basic_answer(question: str) -> str:
    q = (question or "").strip().lower()
    label = config.ROUTER_NAME or agent.load_state().get("identity") or config.HOST
    try:
        if q in ("top", "boros"):
            rows = agent.measure_top(5, 10)
            if not rows:
                return "Tidak ada trafik internet dari perangkat LAN saat ini (atau data koneksi tidak terbaca)."
            return "📊 *Pemakai bandwidth terbesar (5 detik terakhir):*\n" + "\n".join(agent.format_top(rows))
        if q == "kuota":
            data = json.loads(pemakaian_hari_ini())
            if isinstance(data, str):
                return data
            return "📦 *Perkiraan pemakaian hari ini:*\n" + "\n".join(
                f"{i}. {d['perangkat']}: ↓{d['download']} ↑{d['upload']}" for i, d in enumerate(data[:10], 1))
        m = re.fullmatch(r"ping\s+(\S+)", q)
        if m:
            r = json.loads(ping(m.group(1)))
            if isinstance(r, str):
                return r
            return (f"🏓 Ping {m.group(1)} dari router: {r['received']}/{r['sent']} balas, "
                    f"loss {r['loss_pct']:.0f}%, rata-rata {r['avg_ms'] if r['avg_ms'] is not None else '-'} ms")
        m = re.fullmatch(r"cari\s+(.+)", q)
        if m:
            rows = json.loads(cari_perangkat(m.group(1)))
            if not rows:
                return f"Perangkat '{m.group(1)}' tidak ditemukan di DHCP."
            return "🔎 " + "\n".join(f"• {r.get('comment') or r.get('host_name') or '-'} — {r['ip']} ({r['mac']}) {r['status']}"
                                     for r in rows[:10])
        if q in ("status", "cek"):
            snap = agent.take_snapshot()
            if snap.get("unreachable"):
                return f"🔴 Router {label} tidak bisa dihubungi: {snap['unreachable']}"
            issues, _ = checks.evaluate(snap, copy.deepcopy(agent.load_state()))
            res = snap.get("resource") or {}
            lines = [f"📡 *Status {snap.get('identity') or label}*",
                     f"Uptime {res.get('uptime')} · CPU {res.get('cpu_load', 0):.0f}% · RAM sisa {res.get('mem_free_pct') or 0:.0f}%"]
            for t, p in (snap.get("ping") or {}).items():
                lines.append(f"Ping {t}: loss {p['loss_pct']:.0f}%, {p['avg_ms'] if p['avg_ms'] is not None else '-'} ms")
            if snap.get("dhcp"):
                lines.append(f"Perangkat terhubung (DHCP): {snap['dhcp']['bound']}")
            lines += ["", "Masalah:"] + [f"{agent.SEV_ICON.get(v['severity'], '•')} {v['msg']}" for v in issues.values()] \
                if issues else ["✅ Tidak ada masalah terdeteksi."]
            return "\n".join(lines)
    except Exception as e:
        return f"⚠️ Gagal membaca router: {type(e).__name__}: {e}"
    return ""  # bukan perintah yang dikenal → diam (supaya salah ketik tidak dibalas)


def answer(question: str, from_ids=None, channel: str = "dm") -> str:
    """Balasan untuk bot WhatsApp. String kosong = jangan membalas apa pun."""
    q = (question or "").strip()
    with _LOCK:
        # 1) perintah atur bandwidth (#bw ...) & konfirmasinya — TIDAK PERNAH lewat AI
        bw = bandwidth.handle(q, from_ids, channel)
        if bw is not None:
            return bw
        if q.lower() in ("help", "bantuan", "menu", "?"):
            if config.BW_ENABLED and bandwidth._allowed(from_ids):
                return HELP
            # nomor yang hanya boleh bertanya tidak perlu tahu perintah #bw
            return "\n".join(l for l in HELP.splitlines() if "#bw" not in l)
        if not q:
            return ""
        # 2) perintah baca yang persis (status, top, ...) — cepat & tanpa biaya
        basic = basic_answer(q)
        if basic:
            return basic
        # 3) pertanyaan bahasa sehari-hari → tanya pintar (tanpa AI, gratis)
        smart_ans = smart.answer(q)
        if smart_ans:
            if not (config.BW_ENABLED and bandwidth._allowed(from_ids)):
                # nomor yang hanya boleh bertanya tidak diberi petunjuk perintah #bw
                smart_ans = "\n".join(l for l in smart_ans.splitlines() if "#bw" not in l)
            return smart_ans
        # 4) belum dipahami → AI bila API key diisi
        ai_ans = ai.run_agent(q, [_safe(f) for f in TOOLS])
        if ai_ans:
            return ai_ans
        # 5) tetap tidak paham: balas contoh HANYA bila jelas sebuah pertanyaan; obrolan biasa → diam
        return smart.not_understood() if smart.looks_like_question(q) else ""


# ── server HTTP lokal ───────────────────────────────────────────────────────
class _Handler(BaseHTTPRequestHandler):
    def _reply(self, code: int, obj: dict) -> None:
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/health":
            return self._reply(200, {"ok": True, "ai": config.AI_ENABLED})
        self._reply(404, {"error": "not found"})

    def do_POST(self):
        if self.path != "/ask":
            return self._reply(404, {"error": "not found"})
        try:
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(min(n, 10000)) or b"{}")
            question = str(body.get("question", ""))[:1000]
            from_ids = [str(x) for x in (body.get("from_ids") or [body.get("from", "?")])][:6]
            channel = "group" if body.get("channel") == "group" else "dm"
        except (ValueError, json.JSONDecodeError):
            return self._reply(400, {"error": "JSON tidak valid"})
        shown = "#bw ***" if bandwidth.PREFIX_RE.match(question) else question  # jangan catat PIN
        log.info(f"[tanya] {from_ids[0]} ({channel}): {shown!r}")
        self._reply(200, {"answer": answer(question, from_ids, channel)})

    def log_message(self, *args):  # jangan banjiri log
        pass


def start_server(port: int) -> None:
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", port), _Handler)
    except OSError as e:
        log.warning(f"Server tanya-jawab tidak bisa dibuka di port {port}: {e}")
        return
    threading.Thread(target=srv.serve_forever, daemon=True, name="ask-server").start()
    log.info(f"Server tanya-jawab WhatsApp siap di http://127.0.0.1:{port}/ask")
