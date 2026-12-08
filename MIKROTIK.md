# Agent AI Pemantau Jaringan MikroTik

Agent ini memantau router MikroTik (RouterOS v6 dan v7) **24 jam**. Kalau ada gangguan, ia mengirim
**WhatsApp** berisi alert dan **analisis AI (Claude)**: apa yang terjadi, kemungkinan penyebabnya,
dan langkah pengecekan. Setiap pagi ia juga mengirim **laporan harian**.

```
PC kantor (satu LAN dengan router)
  python -m mikrotik_agent --loop
     │  tiap 60 dtk, RouterOS API (read-only, port 8728)
     ▼
  MikroTik ──► snapshot: CPU/RAM/suhu, interface, ping WAN, netwatch, default route, log login
     │
     ▼  aturan + konfirmasi 2x polling (anti alarm palsu)
  masalah BARU ──► Claude menganalisis ──► WhatsApp (daemon lokal → Fonnte)
  masalah PULIH ──► "✅ Pulih (berlangsung X menit)"
  belum pulih  ──► pengingat tiap 60 menit
  jam 07:00    ──► laporan harian + ringkasan AI
  tiap jam     ──► laporan per jam ke nomor pemilik (peringkat 1–10 pemakai terbanyak)
  jam 21:00    ──► laporan tutup operasional ke grup
```

> Agent **tidak pernah mengubah konfigurasi router**. Semua perintahnya hanya `print` dan `ping`,
> dan user router yang dipakai sebaiknya user read-only (lihat langkah 1).

## Cara paling mudah: installer otomatis

1. Klik dua kali **`PASANG_MIKROTIK.bat`**, lalu pilih **Yes** saat Windows meminta izin.
2. Jawab beberapa pertanyaannya. Tekan Enter untuk memakai jawaban default.
3. Saat diminta, buka **Winbox → New Terminal**, tekan **Ctrl+V**, lalu Enter. Perintahnya sudah
   disalin otomatis, termasuk password acak untuk user `ai-monitor`.
4. Selesai. Agent langsung berjalan dan otomatis aktif setiap kali komputer menyala.
   Cek kondisinya kapan saja dengan **`STATUS_MIKROTIK.bat`**.
   Untuk mengganti nomor WhatsApp penerima, klik dua kali **`GANTI_NOMOR_WA.bat`**.

Installer mengerjakan langkah 1–4 di bawah secara otomatis. Bagian berikut hanya perlu dibaca
kalau ingin memasang secara manual atau mengubah pengaturan.

## Yang dipantau

| Cek | Kapan alert | Level |
|-----|-------------|-------|
| Router tak terjangkau lewat API | koneksi gagal | 🔴 kritis |
| Internet putus | semua target ping (dari router) 100% loss | 🔴 kritis |
| Interface down | interface yang sebelumnya up kini mati (WAN/`WATCH_INTERFACES` = kritis) | 🔴/🟠 |
| Default route hilang | tidak ada route 0.0.0.0/0 yang aktif | 🔴 kritis |
| Failover | jalur utama (distance terkecil) mati, trafik lewat jalur cadangan | 🟠 |
| Packet loss / latensi | loss ≥ 50% atau RTT ≥ 150 ms ke target ping | 🟠 |
| Bandwidth WAN penuh | utilisasi ≥ 90% dari kapasitas di `MIKROTIK_WAN_CAPACITY` | 🟠 |
| CPU / RAM / storage | CPU ≥ 85%, RAM sisa ≤ 10%, storage sisa ≤ 5% | 🟠 |
| Suhu | sensor suhu ≥ 70°C | 🟠 |
| Netwatch | host di `/tool netwatch` berstatus down | 🟠 |
| Brute force login | ≥ 5 login gagal sejak polling terakhir (beserta IP penyerang) | 🔵 event |
| Reboot | uptime router turun | 🔵 event |

Semua ambang bisa diubah di file `env`.

Saat internet putus, WhatsApp tentu tidak bisa terkirim. Karena itu pesan disimpan di **antrean**
dan otomatis dikirim begitu internet kembali, bersama pesan "✅ Pulih" dan durasi gangguannya.

---

## Fitur tambahan

| Fitur | Cara mengaktifkan |
|-------|-------------------|
| 🤖 **Analisis AI**: alert disertai penyebab dan langkah perbaikan, plus ringkasan laporan harian | Klik dua kali **`AKTIFKAN_AI.bat`**, lalu tempel API key dari platform.claude.com |
| 💬 **Tanya lewat WhatsApp**: chat ke nomor bot, misalnya `status`, `top`, `kuota`, `ping google.com`, `cari kasir`. Kalau AI aktif, bisa bertanya bebas seperti "kenapa internet lambat?" | Klik dua kali **`PASANG_TANYA_WA.bat`** (memasang Node.js dan bot), lalu scan QR dengan nomor bot |
| 📊 **Perangkat paling boros bandwidth**: muncul otomatis di alert "bandwidth penuh" dan di laporan harian (perkiraan kuota per perangkat), serta lewat perintah `top` / `kuota` | Sudah aktif. Data diambil dari tabel koneksi router tiap 5 menit (`MIKROTIK_TOP_INTERVAL`) |

Siapa yang boleh bertanya ke bot:
- **Chat pribadi**: nomor di `FONNTE_TARGET` (penerima alert), atau daftar `MIKROTIK_WA_ALLOWED=62xxx,62yyy`.
  Untuk menambah nomor lain (misalnya teknisi), klik dua kali **`ATUR_PENANYA_WA.bat`** dan ketik nomornya.
  Nomor tambahan hanya bisa cek/bertanya. Izin `#bw` tetap dikunci ke nomor pemilik lewat `MIKROTIK_BW_ALLOWED`,
  dan menu yang mereka terima tidak menampilkan `#bw`.
- **Grup**: mention bot, lalu awali pertanyaan dengan `jaringan`, `internet`, atau `wifi`. Ini hanya berlaku
  di grup yang terdaftar di `MIKROTIK_WA_GROUPS` (ID grup bisa dilihat di http://127.0.0.1:4001/groups).

### Info gangguan ke grup WhatsApp

Klik dua kali **`ATUR_GRUP_ALERT.bat`**, pilih grup dari daftar, lalu pilih levelnya. Nomor **bot** harus
sudah menjadi anggota grup itu, karena pesannya dikirim oleh bot.

| Level | Yang dikirim ke grup |
|-------|----------------------|
| `kritis` (disarankan) | Internet putus, router tidak bisa dihubungi, link WAN/utama putus, tidak ada default route, lalu kabar saat normal kembali |
| `semua` | Juga peringatan: CPU/RAM, ping jelek, bandwidth penuh, netwatch, failover, login gagal |

Grup tidak menerima pengingat, laporan harian, data pemakai bandwidth, atau analisis AI. Semua itu tetap hanya
untuk nomor `FONNTE_TARGET`. Pengaturannya disimpan di `MIKROTIK_WA_ALERT_GROUP` dan `MIKROTIK_WA_ALERT_GROUP_LEVEL`.

Kalau internet putus total, komputer ini juga tidak bisa mengirim WhatsApp. Pesan disimpan di antrean, lalu
terkirim ke grup begitu internet kembali, bersama kabar pulihnya. Gangguan sebagian (satu ISP putus tapi
failover jalan, link ke cabang putus) langsung terkirim.

### Keamanan & kontrol pemakaian

| Fitur | Cara kerja | Pengaturan |
|-------|-----------|------------|
| 📱 **Perangkat baru** | Saat pertama dipasang, semua perangkat di DHCP dianggap dikenal. Setelah itu setiap MAC yang **baru pertama kali** masuk → alert. Tanya bot: `ada perangkat baru?` | `MIKROTIK_NEW_DEVICE_ALERT=1` |
| ⚙️ **Perubahan pengaturan router** | Log router "... added/changed/removed by user@IP" → alert berisi siapa, kapan, apa. Perubahan oleh bot `#bw` tidak dilaporkan dua kali. Tanya bot: `siapa yang ubah setting router?` | `MIKROTIK_CONFIG_CHANGE_ALERT=1` |
| 💾 **Backup konfigurasi harian** | Klik **`AKTIFKAN_BACKUP.bat`**. Agent login SSH sebagai `ai-monitor` (hanya baca, grup `monitor` diberi policy `ssh`), menjalankan `/export`, dan menyimpan `backups\router-*.rsc`. Password tidak ikut. Bila isinya berubah dari backup sebelumnya → WhatsApp ringkasan baris yang berubah | `MIKROTIK_BACKUP_TIME=12:00`, `MIKROTIK_BACKUP_KEEP=60`, `MIKROTIK_SSH_PORT=22` |
| 📦 **Batas kuota harian** | Perangkat yang melewati N GB sejak laporan pagi → alert 1x per hari, plus tawaran pembatasan | `MIKROTIK_QUOTA_GB=10` (0 = mati) |
| 💡 **Tawaran pembatasan** | Saat kuota lewat, atau saat WAN penuh dan 1 perangkat memakai ≥ 40% kapasitas, bot mengirim **chat pribadi dari nomor bot** ke pemilik: "Batasi ↑2M ↓5M? Balas *ya KODE*". Tidak ada yang berubah tanpa balasan kode yang benar dari nomor `MIKROTIK_BW_ALLOWED` dalam 10 menit. Butuh fitur `#bw` aktif | `MIKROTIK_BW_OFFER=1`, `MIKROTIK_BW_OFFER_RATE=2M/5M`, `MIKROTIK_BW_OFFER_SHARE=40`, `MIKROTIK_BW_OFFER_MIN=10` |
| 📅 **Laporan bulanan ISP** | Tiap tanggal 1: persentase internet tersedia, jumlah & total menit putus, putus terlama, ping rata-rata, pemakaian jalur cadangan, total trafik. Tanya bot: `laporan bulan ini` | `MIKROTIK_MONTHLY_TIME=08:00` |

Memulihkan backup: Winbox → Files → upload file `.rsc`, lalu Terminal: `/import file-name=router-xxxx.rsc`.
Isi ulang password user/PPPoE/WiFi secara manual karena tidak ikut di-backup.

### Cek konfigurasi & keamanan router

Klik dua kali **`CEK_KONFIGURASI.bat`** (atau `python -m mikrotik_agent --audit`). Agent membaca router
(hanya baca) lalu membuat `laporan_konfigurasi.txt`: sistem, interface, IP & route, DHCP & DNS, semua aturan
firewall (filter/NAT/mangle/raw), queue, layanan & user, scheduler/script/netwatch. Di bagian atas ada
**temuan keamanan** (🔴 penting, 🟠 sebaiknya diperbaiki, 🟡 saran), misalnya firewall input belum ada,
user `admin` masih aktif, layanan terbuka dari mana saja, DNS terbuka, belum ada ISP cadangan/queue.
Password tidak pernah ikut; nama user PPPoE disamarkan.

### Pantau perangkat lain (AP TP-Link, switch, server, CCTV)

Klik dua kali **`PANTAU_PERANGKAT.bat`**, lalu tambahkan nama dan IP perangkat (contoh: `BVR LT 1` →
`192.168.3.5`). Agent mem-ping perangkat itu **dari router** setiap polling. Kalau 2 kali berturut-turut
tidak membalas, alert 🔴 dikirim (juga ke grup gangguan), lalu kabar saat menyala lagi. Pengaturannya
disimpan di `MIKROTIK_DEVICES=BVR LT 1=192.168.3.5;BVR LT 2=192.168.3.6`.

Server/PC Windows biasanya memblokir ping. Untuk perangkat seperti itu, isi port saat ditanya (mis. `3389`
= Remote Desktop): agent membuka koneksi TCP dari komputer monitor ke `IP:port`, contoh
`MIKROTIK_DEVICES=Server 5=192.168.3.5:3389;BVR LT 1=192.168.3.245`. Menu **[3]** menambah banyak server
sekaligus dari rentang IP.

Bot juga bisa ditanya: `BVR LT 1 gimana?`, dan `status` menampilkan semua perangkat yang dipantau.

Batasannya: agent hanya tahu hidup/mati (dan waktu ping). Jumlah klien WiFi atau kekuatan sinyal hanya bisa
dibaca dari TP-Link seri Omada (lewat Omada Controller) atau yang mendukung SNMP. Kalau TP-Link dipasang
dalam **mode Router** (kabel MikroTik masuk ke port WAN TP-Link), semua perangkat di belakangnya terlihat
sebagai satu IP, jadi data per perangkat dan `#bw` tidak bisa membedakan mereka. Pakai **mode Access Point**
supaya setiap HP/laptop terlihat sendiri-sendiri.

### Tanya pakai bahasa sehari-hari (tanpa AI)

Bot memahami pertanyaan biasa tanpa API key dan tanpa biaya. Semuanya diproses di komputer ini
(`mikrotik_agent/smart.py`): kata gaul/singkatan diseragamkan (`lemot`, `gmn`, `inet`, `konek`), salah
ketik ringan dikoreksi, lalu dicocokkan ke jenis pertanyaan.

| Contoh pertanyaan | Jawaban |
|-------------------|---------|
| kenapa internet lemot? / internet mati? | Cek lengkap: ping, link ISP, failover, CPU, bandwidth penuh, pemakai terbesar, plus saran |
| internet aman? / wifi gmn? | Ringkasan status |
| siapa yang paling boros? | Pemakai bandwidth terbesar 5 detik terakhir |
| pemakaian hari ini / kuota | Perkiraan pemakaian per perangkat |
| berapa perangkat yang konek? | Jumlah dan daftar perangkat |
| laptop budi pakai berapa? / kasir / 192.168.3.25 | Detail perangkat: online, trafik sekarang, pemakaian hari ini, batas, ping |
| bisa buka youtube? / ping 8.8.8.8 | Ping dari router |
| tadi ada gangguan? / kemarin ada putus? / seminggu ini? | Riwayat gangguan |
| kapan router terakhir restart? / cpu berapa? / suhu? | Uptime dan kondisi router |
| pakai ISP mana? / ada yang coba login? / siapa yang dibatasi? | Jalur internet, login gagal, daftar queue |

Pesan yang jelas berupa pertanyaan tapi tidak dipahami dibalas dengan contoh. Obrolan biasa (bukan
pertanyaan) tidak dibalas. Kalau API key Claude diisi, pertanyaan yang tidak dipahami diteruskan ke AI.

Grup yang dipilih lewat `ATUR_GRUP_ALERT.bat` otomatis juga boleh bertanya: mention bot lalu awali dengan
`internet`, `wifi`, atau `jaringan` (contoh: `@bot internet lemot kenapa?`).

Bot tanya-jawab juga **hanya bisa membaca**. Kalau diminta memblokir perangkat atau me-restart router,
bot menjelaskan bahwa ia tidak bisa melakukannya dan memberikan perintah untuk dijalankan sendiri.

Catatan tentang angka kuota per perangkat: angka ini adalah **perkiraan**. Koneksi yang sangat singkat
(lebih pendek dari jeda pengambilan sampel) tidak terhitung, jadi total sebenarnya bisa sedikit lebih besar.

## Atur batas bandwidth lewat WhatsApp (perintah `#bw`)

Aktifkan dengan klik dua kali **`PASANG_ATUR_BANDWIDTH.bat`**. Bot WhatsApp harus sudah terpasang lebih dulu.

Kirim lewat **chat pribadi** ke nomor bot:

| Perintah | Arti |
|----------|------|
| `#bw PIN batas 192.168.3.25 2M/5M` | Batasi upload 2 Mbps, download 5 Mbps |
| `#bw PIN batas 192.168.3.25 5M` | Upload dan download sama-sama 5 Mbps |
| `#bw PIN hapus 192.168.3.25` | Hapus batas |
| `#bw PIN daftar` | Lihat semua batas buatan bot |

Bot membalas ringkasan perubahan beserta kode acak. Perubahan **baru dijalankan** setelah Anda membalas
`ya KODE` dalam 2 menit. Balas `batal` untuk membatalkan.

**Pengaman yang dipasang:**
1. **Format khusus.** Pesan yang tidak diawali `#bw` tidak pernah dianggap perintah. Pesan lain yang tidak dikenal juga tidak dibalas sama sekali.
2. **PIN 6 digit.** Kalau PIN salah 3 kali, fitur terkunci selama 30 menit.
3. **Konfirmasi kode acak.** Membalas "ya" saja tidak cukup, dan kodenya kedaluwarsa setelah 2 menit.
4. **Hanya nomor yang diizinkan**, dan hanya lewat chat pribadi. Perintah dari grup selalu ditolak.
5. **Hanya IP di jaringan LAN.** IP router sendiri dan IP publik ditolak. Kecepatan harus antara 64k dan 1000M.
6. **Hanya queue buatan bot** (comment `dibuat-bot-wa`) yang boleh diubah. Queue manual Anda tidak disentuh, dan bot menolak membuat batas untuk IP yang sudah punya queue manual.
7. **User router terpisah** (`bw-control`: read, write, api) yang hanya bisa login dari komputer monitor. User ini tidak bisa reboot, mengubah user, atau melihat password.
8. **Tercatat.** Semua permintaan dan perubahan masuk ke `logs/bandwidth_audit.log`. PIN tidak ikut dicatat.

Kalau **FastTrack** aktif di router, sebagian trafik akan melewati batas. Installer akan memberi tahu kalau ini terjadi.
Untuk mematikannya: `/ip firewall filter disable [find action=fasttrack-connection]` (beban CPU router akan naik).

Untuk mematikan fitur ini: isi `MIKROTIK_BW_ENABLED=0` di file `env`, lalu jalankan `/user disable bw-control` di Winbox.

## 1. Siapkan router (sekali saja)

Buka **Winbox → New Terminal**, lalu jalankan baris di bawah. Ganti `192.168.88.10` dengan IP PC yang
menjalankan agent dan `192.168.88.0/24` dengan subnet LAN Anda.

```
# Aktifkan API, hanya boleh diakses dari LAN (JANGAN buka port 8728 ke internet)
/ip service set api disabled=no address=192.168.88.0/24

# Grup read-only: read = lihat data, api = login via API, test = boleh /ping
/user group add name=monitor policy=read,api,test

# User khusus agent. Gunakan password yang kuat; login hanya diizinkan dari IP PC monitor
/user add name=ai-monitor group=monitor password=GANTI_PASSWORD_KUAT address=192.168.88.10/32
```

Opsional, untuk memantau perangkat penting seperti server, printer, CCTV atau AP:

```
/tool netwatch add host=192.168.88.20 interval=30s comment="Server kasir"
/tool netwatch add host=192.168.88.30 interval=30s comment="AP lantai 2"
```

Kalau ingin lebih aman, pakai `api-ssl` (port 8729): `/ip service set api-ssl disabled=no address=...`
(router harus punya sertifikat), lalu set `MIKROTIK_SSL=1` dan `MIKROTIK_PORT=8729`.

## 2. Isi file `env`

Tambahkan baris berikut ke file `env` yang sudah ada (file ini tidak ikut ter-commit):

```
# ── MikroTik ──
MIKROTIK_HOST=192.168.88.1
MIKROTIK_USER=ai-monitor
MIKROTIK_PASSWORD=GANTI_PASSWORD_KUAT
# MIKROTIK_NAME=Router Kantor            # label di pesan (default: identity router)

# Interface WAN + kapasitas paket ISP (Mbps), untuk alert bandwidth penuh
MIKROTIK_WAN_CAPACITY=ether1:100
# Interface yang WAJIB selalu up (kosong = otomatis: yang pernah terlihat up)
# MIKROTIK_WATCH_INTERFACES=ether1,ether2
# Abaikan port yang memang sering dicabut
# MIKROTIK_IGNORE_INTERFACES=ether5

# ── AI (Claude) ──
ANTHROPIC_API_KEY=sk-ant-...             # dari platform.claude.com → API Keys
# MIKROTIK_AI=0                          # matikan analisis AI (alert tetap jalan)
```

WhatsApp memakai `WA_GROUP_ID` (daemon lokal `whatsapp/bot.js`) bila ada, lalu `FONNTE_TOKEN` +
`FONNTE_TARGET`. Fonnte dikirim langsung dari Python, jadi Node.js **tidak wajib**.

<details>
<summary>Semua pengaturan (opsional) dan nilai default-nya</summary>

| Variabel | Default | Keterangan |
|----------|---------|------------|
| `MIKROTIK_PORT` | `8728` | `8729` untuk api-ssl |
| `MIKROTIK_SSL` | `0` | `1` = pakai api-ssl |
| `MIKROTIK_LEGACY_LOGIN` | `0` | `1` untuk RouterOS lebih lama dari 6.43 |
| `MIKROTIK_TIMEOUT` | `10` | detik |
| `MIKROTIK_INTERVAL` | `60` | jeda polling (detik) |
| `MIKROTIK_CONFIRM_POLLS` | `2` | masalah harus muncul N polling berturut-turut sebelum alert |
| `MIKROTIK_REMIND_MIN` | `60` | pengingat jika belum pulih (menit) |
| `MIKROTIK_SEND_VIA_BOT` | `1` | alert & laporan dikirim **dari nomor bot** (whatsapp/bot.js) ke `FONNTE_TARGET`; Fonnte hanya cadangan bila bot tidak jalan. `0` = selalu lewat Fonnte |
| `MIKROTIK_REPORT_TIME` | `07:00` | jam laporan harian (kosongkan untuk mematikan) |
| `MIKROTIK_STATUS_TIMES` | `00-23` | laporan per jam ke `FONNTE_TARGET`: jumlah perangkat terhubung + peringkat pemakai terbanyak 1 jam terakhir. Rentang `07-21` = tiap jam 07:00–21:00, atau daftar `12:00,17:00`. Jadwal terlewat > 60 menit tidak dikirim. Kosongkan untuk mematikan |
| `MIKROTIK_STATUS_GROUP` | `0` | `1` = laporan per jam juga dikirim ke grup gangguan |
| `MIKROTIK_CLOSING_TIME` | `21:00` | laporan tutup operasional ke grup gangguan: perangkat terhubung, total pemakaian, peringkat pemakai terbanyak hari ini, gangguan hari ini. Tanpa grup → ke nomor pemilik. Kosongkan untuk mematikan |
| `MIKROTIK_TOP_N` | `10` | jumlah peringkat yang ditampilkan |
| `MIKROTIK_PING_TARGETS` | `8.8.8.8,1.1.1.1` | target ping dari router |
| `MIKROTIK_PING_COUNT` | `4` | |
| `MIKROTIK_PING_LOSS_PCT` | `50` | |
| `MIKROTIK_PING_RTT_MS` | `150` | |
| `MIKROTIK_CPU_PCT` | `85` | |
| `MIKROTIK_MEM_FREE_PCT` | `10` | |
| `MIKROTIK_DISK_FREE_PCT` | `5` | |
| `MIKROTIK_TEMP_C` | `70` | |
| `MIKROTIK_LOGIN_FAIL_MAX` | `5` | login gagal per polling |
| `MIKROTIK_WAN_UTIL_PCT` | `90` | |
| `MIKROTIK_CHECK_DEFAULT_ROUTE` | `1` | |
| `MIKROTIK_AI_MODEL` | `claude-opus-5-5` | bisa diganti `claude-sonnet-5-5` agar lebih hemat |
| `MIKROTIK_AI_EFFORT` | `medium` | `low` / `medium` / `high` |
| `MIKROTIK_STATE_FILE` | `logs/mikrotik_state.json` | baseline dan riwayat insiden |

</details>

## 3. Install dan uji

```powershell
cd C:\Users\user\Documents\BVR-DB
pip install -r requirements.txt

# Cek koneksi: tampilkan snapshot router + masalah yang terdeteksi (tidak kirim WA)
python -m mikrotik_agent --test

# Satu kali polling, pesan dicetak ke layar (bukan WA)
python -m mikrotik_agent --once --dry-run

# Coba laporan harian (dikirim ke WA)
python -m mikrotik_agent --report
```

Kalau `--test` gagal:
- `Connection refused` / `timed out`: service API belum aktif, IP salah, atau `address=` di `/ip service` tidak mencakup IP PC.
- `invalid user name or password`: cek user/password, dan `address=` di `/user` harus cocok dengan IP PC.
- `ping: ... not enough permissions`: grup user belum punya policy `test`.

## 4. Jalankan otomatis 24 jam (Windows)

Buka **Task Scheduler → Create Task**:
- **General**: centang *Run whether user is logged on or not*
- **Triggers**: *At startup*
- **Actions**: Start a program → `C:\Users\user\Documents\BVR-DB\run_mikrotik.bat`
- **Settings**: hilangkan centang *Stop the task if it runs longer than…*

`run_mikrotik.bat` menjalankan `--loop` dan otomatis restart kalau proses berhenti. Log tersimpan di
`logs/mikrotik_YYYY-MM-DD.log`.

Perintah lain:

```powershell
python -m mikrotik_agent --reset     # hapus baseline/riwayat, mis. setelah ganti topologi
```

## Biaya AI

Claude **hanya dipanggil saat ada masalah baru** dan sekali sehari untuk laporan, bukan di setiap
polling. Pada kondisi jaringan normal biasanya hanya 1–5 panggilan per hari. Kalau ingin lebih hemat,
set `MIKROTIK_AI_MODEL=claude-sonnet-5-5`, atau `MIKROTIK_AI=0` untuk memakai alert saja tanpa AI.

## Tes

```powershell
python -m pytest tests/test_mikrotik_agent.py -q
```

Tes memakai router tiruan, jadi tidak memerlukan router asli, API key, atau WhatsApp.
