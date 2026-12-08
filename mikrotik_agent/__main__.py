"""CLI agent MikroTik.

  python -m mikrotik_agent --test          cek koneksi & tampilkan snapshot (tanpa kirim WA)
  python -m mikrotik_agent --once          satu kali polling (untuk Task Scheduler tiap menit)
  python -m mikrotik_agent --loop          jalan terus (polling tiap MIKROTIK_INTERVAL detik
                                           + laporan harian jam MIKROTIK_REPORT_TIME)
  python -m mikrotik_agent --report        kirim laporan harian sekarang
  python -m mikrotik_agent --ask "kenapa internet lambat?"   tanya-jawab (sama seperti lewat WhatsApp)
  python -m mikrotik_agent --cari BVR      cari perangkat di DHCP router
  python -m mikrotik_agent --ping 192.168.3.5   ping dari router
  tambahkan --dry-run untuk mencetak pesan ke layar, bukan ke WhatsApp
"""
from __future__ import annotations
import argparse
import copy
import json
import os
import sys
from datetime import datetime

from . import agent, checks, config


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m mikrotik_agent", description="AI agent pemantau jaringan MikroTik")
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--test", action="store_true", help="cek koneksi & tampilkan snapshot")
    mode.add_argument("--once", action="store_true", help="satu kali polling")
    mode.add_argument("--loop", action="store_true", help="polling terus-menerus")
    mode.add_argument("--report", action="store_true", help="kirim laporan harian sekarang")
    mode.add_argument("--ask", metavar="PERTANYAAN", help="tanya kondisi jaringan (AI bila ada API key)")
    mode.add_argument("--bw-test", action="store_true", help="uji user router untuk atur bandwidth")
    mode.add_argument("--cari", metavar="KATA", help="cari perangkat di DHCP router (nama/IP/MAC)")
    mode.add_argument("--ping", metavar="ALAMAT", help="ping sebuah alamat dari router")
    mode.add_argument("--backup", action="store_true", help="backup konfigurasi router sekarang (SSH)")
    mode.add_argument("--bulanan", action="store_true", help="tampilkan laporan ISP bulan ini")
    mode.add_argument("--audit", action="store_true", help="ringkasan konfigurasi router + cek keamanan")
    mode.add_argument("--reset", action="store_true", help="hapus state (baseline interface, riwayat)")
    ap.add_argument("--dry-run", action="store_true", help="cetak pesan ke layar, jangan kirim WhatsApp")
    args = ap.parse_args(argv)

    agent.setup_logging()

    if args.reset:
        if os.path.exists(config.STATE_FILE):
            os.remove(config.STATE_FILE)
        print(f"State dihapus: {config.STATE_FILE}")
        return 0

    missing = config.validate()
    if missing:
        print("Konfigurasi belum lengkap di file `env`: " + ", ".join(missing), file=sys.stderr)
        return 2

    if args.test:
        snap = agent.take_snapshot()
        issues, metrics = checks.evaluate(snap, copy.deepcopy(agent.load_state()))
        print(json.dumps(snap, indent=2, ensure_ascii=False, default=str))
        print("\nMasalah terdeteksi saat ini:" if issues else "\nTidak ada masalah terdeteksi.")
        for v in issues.values():
            print(f"  {agent.SEV_ICON.get(v['severity'], '•')} {v['msg']}")
        return 1 if snap.get("unreachable") else 0

    if args.ask is not None:
        from . import ask
        print(ask.answer(args.ask) or "(tidak ada balasan — bukan perintah yang dikenal)")
        return 0

    if args.cari is not None:
        from . import routeros
        rows = agent.with_router(lambda api: routeros.find_devices(api, args.cari))
        for r in rows:
            print(f"{r['ip']}|{r.get('comment') or r.get('host_name') or '-'}|{r.get('mac')}|{r.get('status')}")
        return 0 if rows else 1

    if args.ping is not None:
        from . import routeros
        r = agent.with_router(lambda api: routeros.probe(api, args.ping, 3))
        how = f"port {r['port']} dari komputer ini" if r.get("port") else "ping dari router"
        print(f"{how}: {r['received']}/{r['sent']} balas, {r['avg_ms'] if r['avg_ms'] is not None else '-'} ms")
        return 0 if r["received"] else 1

    if args.audit:
        from . import audit
        text, _ = agent.with_router(audit.build_report)
        path = os.path.join(config._HERE, "laporan_konfigurasi.txt")
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        print(text)
        print(f"Disimpan di: {path}")
        return 0

    if args.backup:
        from . import backup
        ok, msg = backup.run_backup()
        print(("OK  " + (msg or "Backup tersimpan (tidak ada perubahan).")) if ok else "GAGAL: " + msg)
        return 0 if ok else 1

    if args.bulanan:
        st = agent.load_state()
        ym = datetime.now().strftime("%Y-%m")
        mo = (st.get("monthly") or {}).get(ym)
        print(agent.monthly_message(ym, mo, st.get("identity") or config.HOST, partial=True) if mo
              else "Belum ada data bulan ini.")
        return 0

    if args.bw_test:
        from . import bandwidth
        ok, msg = bandwidth.self_test()
        print(("OK  " if ok else "GAGAL: ") + msg)
        return 0 if ok else 1

    if args.loop:
        try:
            agent.run_loop(args.dry_run)
        except KeyboardInterrupt:
            print("\nDihentikan.")
        return 0

    state = agent.load_state()
    try:
        if args.once:
            agent.poll(state, args.dry_run)
        else:
            agent.report(state, args.dry_run)
    finally:
        agent.save_state(state)
    return 0


if __name__ == "__main__":
    sys.exit(main())
