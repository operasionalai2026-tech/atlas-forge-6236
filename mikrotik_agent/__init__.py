"""AI agent pemantau jaringan MikroTik (RouterOS v6 & v7).

Alur tiap polling:
  1. routeros.collect()  — ambil snapshot router lewat RouterOS API (read-only)
  2. checks.evaluate()   — cek aturan (CPU, RAM, interface, ping WAN, netwatch,
                           default route, login gagal, suhu, reboot, trafik)
  3. agent.poll()        — bandingkan dgn state sebelumnya: masalah BARU / PULIH
  4. ai.diagnose()       — (opsional) Claude menganalisis & memberi saran
  5. notifier            — kirim WhatsApp (daemon lokal → fallback Fonnte)

Jalankan:  python -m mikrotik_agent --help
"""
