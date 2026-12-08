# Aktifkan backup konfigurasi router harian (dipanggil oleh AKTIFKAN_BACKUP.bat).
# Agent login lewat SSH sebagai ai-monitor (HANYA BACA) dan menjalankan /export.
# Password/secret tidak ikut tersimpan. File disimpan di folder backups\ di komputer ini.
. (Join-Path $PSScriptRoot 'mikrotik_helpers.ps1')
Set-Location -Path $Root
if (-not (Test-Path $EnvFile)) { Gagal 'File env belum ada. Jalankan PASANG_MIKROTIK.bat dulu.' }
$py = Cari-Python
if (-not $py) { Gagal 'Python tidak ditemukan. Jalankan PASANG_MIKROTIK.bat dulu.' }
$env:PYTHONIOENCODING = 'utf-8'

Judul 'Langkah 1/4: Memasang komponen SSH (paramiko)'
& $py -m pip install --disable-pip-version-check -q -r (Join-Path $Root 'requirements.txt')
if ($LASTEXITCODE -ne 0) { Gagal 'pip install gagal. Cek koneksi internet komputer ini.' }
Ok 'Komponen terpasang'

Judul 'Langkah 2/4: Izinkan user ai-monitor membaca lewat SSH'
$rsc = '/user group set [find name=monitor] policy=read,api,test,ssh'
try { Set-Clipboard -Value $rsc } catch {}
Write-Host ''
Write-Host 'Perintah router SUDAH DISALIN otomatis:' -ForegroundColor Yellow
Write-Host "   $rsc"
Write-Host '  1. Buka Winbox > New Terminal'
Write-Host '  2. Tekan Ctrl+V lalu Enter'
Write-Host '  3. JANGAN menyalin tulisan apa pun dari jendela ini sebelum menempel ke Winbox!' -ForegroundColor Red
Info 'Perintah ini hanya menambah izin login SSH untuk user pemantau. User itu tetap HANYA BACA'
Info '(tidak bisa mengubah pengaturan) dan hanya bisa login dari komputer ini.'
Read-Host 'Kalau sudah ditempel di Winbox, tekan Enter di sini'

Judul 'Langkah 3/4: Mencoba backup pertama'
while ($true) {
    & $py -m mikrotik_agent --backup
    if ($LASTEXITCODE -eq 0) { Ok 'Backup berhasil. File ada di folder backups'; break }
    Peringatan 'Backup gagal. Penyebab umum:'
    Info '  - "Authentication failed"   : perintah di Langkah 2 belum ditempel ke Winbox.'
    Info '  - "Connection refused" / timeout : layanan SSH router mati. Cek di Winbox:'
    Info '        IP > Services > ssh  harus aktif (tidak dicoret).'
    Info '        Kalau kolom Available From diisi, pastikan IP komputer ini termasuk.'
    Info '  - Port SSH bukan 22        : tambahkan baris MIKROTIK_SSH_PORT=xxxx di file env.'
    if (-not (YaTidak 'Coba lagi?')) { Gagal 'Backup belum aktif. Jalankan file ini lagi setelah diperbaiki.' }
}

Judul 'Langkah 4/4: Jadwal backup harian'
$jam = ''
while ($true) {
    $jam = (Tanya 'Jam backup setiap hari (komputer ini harus menyala)' '12:00').Trim()
    if ($jam -match '^([01]?\d|2[0-3]):[0-5]\d$') { break }
    Peringatan '  Format jam: HH:MM, contoh 12:00'
}
$lines = @(Baca-Env | Where-Object { $_ -notmatch '^MIKROTIK_BACKUP_TIME=' })
$lines += "MIKROTIK_BACKUP_TIME=$jam"
Tulis-Env $lines
Ok "Backup otomatis setiap hari jam $jam"
MuatUlang-Agent

Write-Host ''
Write-Host 'Selesai.' -ForegroundColor Cyan
Write-Host '- Kalau pengaturan router berubah dibanding backup sebelumnya, Anda dikirimi ringkasannya.'
Write-Host '- File backup ada di folder backups (60 file terakhir disimpan).'
Write-Host '- Simpan juga salinannya di flashdisk/Google Drive sesekali.' -ForegroundColor Yellow
