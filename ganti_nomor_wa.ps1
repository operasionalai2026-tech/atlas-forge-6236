# Ganti nomor WhatsApp penerima alert MikroTik (dipanggil oleh GANTI_NOMOR_WA.bat)
$ErrorActionPreference = 'Continue'
Set-Location -Path $PSScriptRoot
$EnvFile = Join-Path $PSScriptRoot 'env'
if (-not (Test-Path $EnvFile)) { Write-Host 'File env belum ada. Jalankan PASANG_MIKROTIK.bat dulu.' -ForegroundColor Red; exit 1 }
$lines = @(Get-Content -Path $EnvFile -Encoding UTF8)

$lama = $lines | Where-Object { $_ -match '^FONNTE_TARGET=' } | Select-Object -First 1
if ($lama) { Write-Host ("Nomor penerima sekarang: " + $lama.Substring('FONNTE_TARGET='.Length)) -ForegroundColor Cyan }
Write-Host 'Ketik nomor baru. Untuk beberapa nomor, pisahkan dengan koma.'
Write-Host 'Contoh: 081234567890   atau   081234567890,085711112222'

while ($true) {
    $input1 = Read-Host 'Nomor WhatsApp penerima'
    $nomor = @()
    $valid = $true
    foreach ($n in ($input1 -split ',')) {
        $n = $n -replace '[\s\-\+]', ''
        if (-not $n) { continue }
        if ($n -match '^0') { $n = '62' + $n.Substring(1) }
        if ($n -notmatch '^\d{9,15}$') { $valid = $false; Write-Host "  '$n' bukan nomor yang valid." -ForegroundColor Yellow }
        $nomor += $n
    }
    if ($valid -and $nomor.Count -gt 0) { break }
    Write-Host '  Ketik angka saja, contoh: 081234567890' -ForegroundColor Yellow
}
$target = $nomor -join ','

$lines = @($lines | Where-Object { $_ -notmatch '^FONNTE_TARGET=' })
$lines += "FONNTE_TARGET=$target"
[System.IO.File]::WriteAllLines($EnvFile, [string[]]$lines, (New-Object System.Text.UTF8Encoding($false)))
Write-Host "OK  Nomor penerima diganti menjadi: $target" -ForegroundColor Green

# Muat ulang agent: hentikan proses python agent; run_mikrotik.bat otomatis menyalakannya lagi
# (dengan nomor baru) dalam 10 detik. Kalau jadwal belum jalan, nyalakan.
$procs = Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -like '*mikrotik_agent*' }
foreach ($p in $procs) { Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }
$task = Get-ScheduledTask -TaskName 'Agent MikroTik' -ErrorAction SilentlyContinue
if ($task -and $task.State -ne 'Running') { Start-ScheduledTask -TaskName 'Agent MikroTik' -ErrorAction SilentlyContinue }
if ($procs -or $task) { Write-Host 'OK  Agent dimuat ulang dengan nomor baru.' -ForegroundColor Green }
else { Write-Host 'Agent belum berjalan. Nomor baru dipakai saat agent dinyalakan.' -ForegroundColor Gray }

$py = $null
$cmd = Get-Command python -ErrorAction SilentlyContinue
if ($cmd -and $cmd.Source -notlike '*WindowsApps*') { $py = $cmd.Source }
if (-not $py) {
    $f = Get-ChildItem "$env:LOCALAPPDATA\Programs\Python\Python3*\python.exe" -ErrorAction SilentlyContinue | Sort-Object FullName -Descending | Select-Object -First 1
    if ($f) { $py = $f.FullName }
}
if ($py) {
    $j = Read-Host 'Kirim pesan uji ke nomor baru? (Y/n)'
    if ([string]::IsNullOrWhiteSpace($j) -or $j.Trim().ToLower().StartsWith('y')) {
        & $py -c "from mikrotik_agent.notify import send_whatsapp; import sys; sys.exit(0 if send_whatsapp('Tes: nomor ini sekarang menerima alert jaringan MikroTik.') else 1)"
        if ($LASTEXITCODE -eq 0) { Write-Host 'OK  Pesan uji terkirim. Cek WhatsApp.' -ForegroundColor Green }
        else { Write-Host 'Pesan uji GAGAL. Cek token Fonnte dan pastikan device di fonnte.com berstatus connected.' -ForegroundColor Yellow }
    }
}
