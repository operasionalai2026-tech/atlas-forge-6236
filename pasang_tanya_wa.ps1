# Pasang bot tanya-jawab jaringan lewat WhatsApp - dipanggil oleh PASANG_TANYA_WA.bat
. (Join-Path $PSScriptRoot 'mikrotik_helpers.ps1')
Set-Location -Path $Root
$WaDir = Join-Path $Root 'whatsapp'
$BotTask = 'WhatsApp Bot MikroTik'

Write-Host ''
Write-Host '  PASANG BOT TANYA-JAWAB JARINGAN LEWAT WHATSAPP' -ForegroundColor Yellow
Info 'Setelah selesai, Anda bisa chat ke nomor bot, misalnya "status", "top",'
Info 'atau (kalau AI aktif) "kenapa internet lambat?", dan bot menjawab dari data router.'

if (-not (Test-Path $EnvFile)) { Gagal 'File env belum ada. Jalankan PASANG_MIKROTIK.bat dulu.' }

# --- 1. Node.js ---
Judul 'Langkah 1/5: Memeriksa Node.js'
function Refresh-Path {
    $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')
}
$node = Get-Command node -ErrorAction SilentlyContinue
if (-not $node) {
    Info 'Node.js belum ada. Mencoba memasang otomatis (winget)...'
    $wg = Get-Command winget -ErrorAction SilentlyContinue
    if ($wg) {
        & winget install -e --id OpenJS.NodeJS.LTS --accept-source-agreements --accept-package-agreements --silent
        Refresh-Path
        $node = Get-Command node -ErrorAction SilentlyContinue
    }
}
if (-not $node) { Gagal 'Node.js belum terpasang. Install versi LTS dari https://nodejs.org lalu jalankan file ini lagi.' }
Ok ("Node.js " + (& node --version))

# --- 2. Library bot ---
Judul 'Langkah 2/5: Memasang library bot (1-3 menit)'
Push-Location $WaDir
& npm install --no-audit --no-fund --omit=dev
$npmOk = ($LASTEXITCODE -eq 0)
Pop-Location
if (-not $npmOk) { Gagal 'npm install gagal. Cek koneksi internet lalu ulangi.' }
Ok 'Library bot terpasang'

# --- 3. Tautkan nomor WhatsApp bot ---
Judul 'Langkah 3/5: Menautkan nomor WhatsApp bot'
$target = (Baca-Env | Where-Object { $_ -match '^FONNTE_TARGET=' } | Select-Object -First 1)
if ($target) { $target = $target.Substring('FONNTE_TARGET='.Length) }
Info 'Bot butuh SATU nomor WhatsApp sebagai "nomor bot" (boleh nomor pengirim Fonnte).'
Info "PENTING: jangan pakai nomor Anda sendiri yang menerima alert ($target),"
Info 'karena dari nomor itulah Anda akan chat ke bot.'

$task = Get-ScheduledTask -TaskName $BotTask -ErrorAction SilentlyContinue
if ($task) { Stop-ScheduledTask -TaskName $BotTask -ErrorAction SilentlyContinue }
[void](Hentikan-Proses '*bot.js*')
Start-Sleep -Seconds 2

function Bot-Tersambung {
    try {
        $h = Invoke-RestMethod -Uri 'http://127.0.0.1:4001/health' -TimeoutSec 3
        return [bool]$h.connected
    } catch { return $false }
}

$qrPng = Join-Path $WaDir 'qr.png'
Remove-Item $qrPng -ErrorAction SilentlyContinue
$win = Start-Process -FilePath 'cmd.exe' -ArgumentList '/k', "cd /d `"$WaDir`" && node bot.js" -PassThru
Info 'Jendela bot dibuka. Menunggu QR code / sambungan...'
Info 'Di HP nomor bot: WhatsApp > titik tiga > Perangkat tertaut > Tautkan perangkat > scan QR.'
$qrDibuka = $false
$batas = (Get-Date).AddMinutes(5)
while ((Get-Date) -lt $batas) {
    if (Bot-Tersambung) { break }
    if (-not $qrDibuka -and (Test-Path $qrPng)) { Start-Process $qrPng; $qrDibuka = $true; Info 'Gambar QR dibuka, silakan scan.' }
    Start-Sleep -Seconds 3
}
if (-not (Bot-Tersambung)) {
    [void](Hentikan-Proses '*bot.js*')
    if ($win) { Stop-Process -Id $win.Id -Force -ErrorAction SilentlyContinue }
    Gagal 'Nomor bot belum tertaut dalam 5 menit. Jalankan file ini lagi dan scan QR-nya.'
}
Ok 'Nomor bot tersambung (sesi tersimpan, tidak perlu scan lagi)'
Start-Sleep -Seconds 5   # beri waktu sesi tersimpan
[void](Hentikan-Proses '*bot.js*')
if ($win) { Stop-Process -Id $win.Id -Force -ErrorAction SilentlyContinue }
Remove-Item $qrPng -ErrorAction SilentlyContinue

# --- 4. Jalankan otomatis ---
Judul 'Langkah 4/5: Menjalankan bot otomatis 24 jam'
try {
    Daftar-Jadwal $BotTask (Join-Path $WaDir 'start-daemon.bat')
    Ok "Jadwal '$BotTask' dibuat (jalan sekarang & setiap komputer menyala)"
} catch {
    Peringatan "Jadwal gagal dibuat: $($_.Exception.Message)"
    Info 'Sebagai gantinya, klik dua kali whatsapp\start-daemon.bat dan biarkan jendelanya terbuka.'
}
MuatUlang-Agent

# --- 5. Cek ---
Judul 'Langkah 5/5: Memeriksa'
Info 'Menunggu bot & agent siap (sekitar 30 detik)...'
$batas = (Get-Date).AddSeconds(60)
$botOk = $false; $agentOk = $false
while ((Get-Date) -lt $batas -and -not ($botOk -and $agentOk)) {
    Start-Sleep -Seconds 5
    $botOk = Bot-Tersambung
    try { $agentOk = [bool](Invoke-RestMethod -Uri 'http://127.0.0.1:4002/health' -TimeoutSec 3).ok } catch { $agentOk = $false }
}
if ($botOk) { Ok 'Bot WhatsApp tersambung' } else { Peringatan 'Bot WhatsApp belum tersambung. Cek lagi beberapa menit lagi dengan STATUS_MIKROTIK.bat.' }
if ($agentOk) { Ok 'Agent MikroTik siap menjawab' } else { Peringatan 'Agent belum siap. Tunggu 1 menit; kalau tetap, cek STATUS_MIKROTIK.bat.' }

Write-Host ''
Write-Host '  SELESAI!' -ForegroundColor Green
Write-Host "  Dari WhatsApp nomor $target, kirim chat ke nomor bot:"
Write-Host '    status   - kondisi router & internet'
Write-Host '    top      - perangkat paling boros bandwidth sekarang'
Write-Host '    kuota    - perkiraan pemakaian per perangkat hari ini'
Write-Host '    ping google.com  /  cari kasir'
Write-Host '  Kalau AI aktif (AKTIFKAN_AI.bat), boleh tanya bebas: "kenapa internet lambat?"'
Write-Host '  Nomor lain yang boleh bertanya: tambahkan MIKROTIK_WA_ALLOWED=62xxx,62yyy di file env.'
