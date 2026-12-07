# Aktifkan pengatur bandwidth lewat WhatsApp (perintah #bw) - dipanggil oleh PASANG_ATUR_BANDWIDTH.bat
. (Join-Path $PSScriptRoot 'mikrotik_helpers.ps1')
Set-Location -Path $Root

Write-Host ''
Write-Host '  AKTIFKAN PENGATUR BANDWIDTH LEWAT WHATSAPP' -ForegroundColor Yellow
Info 'Pengaman: format khusus #bw + PIN, konfirmasi kode acak, hanya nomor Anda (chat pribadi),'
Info 'PIN salah 3x = terkunci 30 menit, bot hanya mengubah queue buatannya sendiri, semua tercatat.'

$py = Cari-Python
if (-not $py) { Gagal 'Python tidak ditemukan. Jalankan PASANG_MIKROTIK.bat dulu.' }
if (-not (Test-Path $EnvFile)) { Gagal 'File env belum ada. Jalankan PASANG_MIKROTIK.bat dulu.' }

# --- 1. IP komputer ---
Judul 'Langkah 1/5: IP komputer ini'
$pcIp = ''
$net = Get-NetIPConfiguration -ErrorAction SilentlyContinue |
    Where-Object { $_.IPv4DefaultGateway -and $_.NetAdapter.Status -eq 'Up' } | Select-Object -First 1
if ($net) { $pcIp = @($net.IPv4Address)[0].IPAddress }
$pcIp = TanyaIP 'IP komputer ini' $pcIp

# --- 2. PIN ---
Judul 'Langkah 2/5: PIN rahasia'
Info 'PIN wajib ditulis di setiap perintah #bw. Pilih 6 angka yang mudah Anda ingat'
Info 'tapi sulit ditebak orang lain (jangan 123456, 000000, tanggal lahir, dsb).'
while ($true) {
    $pin = (Read-Host 'Ketik PIN 6 angka (Enter = dibuatkan acak)').Trim()
    if (-not $pin) { $pin = Acak 6 '0123456789'; break }
    if ($pin -notmatch '^\d{6}$') { Peringatan '  PIN harus tepat 6 angka.'; continue }
    if ($pin -match '^(\d)\1{5}$' -or '012345678901234567890' -like "*$pin*" -or '987654321098765432109' -like "*$pin*") {
        Peringatan '  PIN terlalu mudah ditebak. Pilih yang lain.'; continue
    }
    break
}
Ok "PIN Anda: $pin   (CATAT dan simpan, jangan dibagikan)"

# --- 3. User router khusus ---
Judul 'Langkah 3/5: User router khusus pengatur bandwidth'
$pw = Acak 20 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789'
$rsc = @"
/user group add name=bw-control policy=read,write,api
/user add name=bw-control group=bw-control password=$pw address=$pcIp/32
/user set [find name=bw-control] group=bw-control password=$pw address=$pcIp/32
"@
$rscFile = Join-Path $Root 'perintah_router_bw.txt'
Set-Content -Path $rscFile -Value $rsc -Encoding ASCII
try { Set-Clipboard -Value $rsc } catch {}
Write-Host ''
Write-Host 'Perintah router SUDAH DISALIN otomatis. Sekarang:' -ForegroundColor Yellow
Write-Host '  1. Buka Winbox > New Terminal'
Write-Host '  2. Tekan Ctrl+V lalu Enter'
Write-Host '  3. JANGAN menyalin tulisan apa pun dari jendela ini sebelum menempel ke Winbox!' -ForegroundColor Red
Write-Host ''
Info 'Kalau muncul "already exists" atau "already have" di Winbox, itu NORMAL (baris ketiga tetap memperbarui).'
Info 'User ini hanya bisa login dari komputer ini, lewat API, dan TIDAK bisa reboot/ubah user/lihat password.'
Read-Host 'Kalau sudah ditempel di Winbox, tekan Enter di sini'

# --- 4. Simpan & uji ---
Judul 'Langkah 4/5: Menyimpan & menguji'
$lines = @(Baca-Env | Where-Object { $_ -notmatch '^MIKROTIK_BW_(ENABLED|USER|PASSWORD|PIN)=' })
$lines += 'MIKROTIK_BW_ENABLED=1'
$lines += 'MIKROTIK_BW_USER=bw-control'
$lines += "MIKROTIK_BW_PASSWORD=$pw"
$lines += "MIKROTIK_BW_PIN=$pin"
Tulis-Env $lines
Ok 'Pengaturan disimpan di file env'
$ftAktif = $false
while ($true) {
    $out = & $py -m mikrotik_agent --bw-test 2>&1 | ForEach-Object { "$_" }
    $code = $LASTEXITCODE
    $out | Select-Object -Last 3 | ForEach-Object { Write-Host $_ }
    if ($code -eq 0) { $ftAktif = ($out -join ' ') -match 'FastTrack'; break }
    Peringatan 'Penyebab umum: perintah di Langkah 3 belum ditempel/di-Enter di Winbox, atau IP komputer salah.'
    if (-not (YaTidak 'Coba lagi?')) { Gagal 'Uji belum berhasil. Kirim tulisan di atas ke Claude untuk dibantu.' }
}
Remove-Item $rscFile -ErrorAction SilentlyContinue

# --- 5. Muat ulang agent & bot ---
Judul 'Langkah 5/5: Memuat ulang agent & bot WhatsApp'
MuatUlang-Agent
if ((Hentikan-Proses '*bot.js*') -gt 0) { Ok 'Bot WhatsApp dimuat ulang (aktif lagi dalam beberapa detik)' }
else { Peringatan 'Bot WhatsApp belum berjalan. Pasang dulu dengan PASANG_TANYA_WA.bat.' }

if ($ftAktif) {
    Write-Host ''
    Peringatan 'PERHATIAN: FastTrack di router AKTIF. Trafik yang di-FastTrack melewati batas bandwidth,'
    Peringatan 'sehingga batas bisa tidak terasa. Untuk mematikannya, jalankan di Winbox Terminal:'
    Write-Host '    /ip firewall filter disable [find action=fasttrack-connection]'
    Info '(Konsekuensi: beban CPU router naik. Agent akan memberi tahu kalau CPU terlalu tinggi.)'
}

Write-Host ''
Write-Host '  SELESAI! Cara memakai (chat PRIBADI ke nomor bot):' -ForegroundColor Green
Write-Host "    #bw $pin batas 192.168.3.25 2M/5M   -> batasi upload 2 Mbps / download 5 Mbps"
Write-Host "    #bw $pin batas 192.168.3.25 5M      -> upload & download sama 5 Mbps"
Write-Host "    #bw $pin hapus 192.168.3.25         -> hapus batas"
Write-Host "    #bw $pin daftar                     -> lihat semua batas buatan bot"
Write-Host '  Bot membalas kode konfirmasi -> balas: ya KODE   (atau: batal)'
Write-Host "  PIN Anda: $pin  - catat sekarang. Lupa PIN? jalankan file ini lagi." -ForegroundColor Yellow
