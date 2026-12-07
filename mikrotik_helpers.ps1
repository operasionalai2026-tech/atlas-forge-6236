# Fungsi bersama untuk skrip pemasangan agent MikroTik (di-dot-source, bukan dijalankan langsung).
$ErrorActionPreference = 'Continue'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch {}
$Root = $PSScriptRoot
$EnvFile = Join-Path $Root 'env'

function Judul($t) { Write-Host ''; Write-Host "==== $t ====" -ForegroundColor Cyan }
function Info($t) { Write-Host $t -ForegroundColor Gray }
function Ok($t) { Write-Host "OK  $t" -ForegroundColor Green }
function Peringatan($t) { Write-Host $t -ForegroundColor Yellow }
function Gagal($t) { Write-Host ''; Write-Host "GAGAL: $t" -ForegroundColor Red; exit 1 }
function YaTidak($pesan) {
    $j = Read-Host "$pesan (Y/n)"
    return ([string]::IsNullOrWhiteSpace($j) -or $j.Trim().ToLower().StartsWith('y'))
}

function Cari-Python {
    if ($env:PYTHON_EXE -and (Test-Path $env:PYTHON_EXE)) { return $env:PYTHON_EXE }
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source -notlike '*WindowsApps*') { return $cmd.Source }
    $f = Get-ChildItem -Path "$env:LOCALAPPDATA\Programs\Python\Python3*\python.exe", "$env:ProgramFiles\Python3*\python.exe" -ErrorAction SilentlyContinue |
        Sort-Object FullName -Descending | Select-Object -First 1
    if ($f) { return $f.FullName }
    return $null
}

function Baca-Env {
    if (Test-Path $EnvFile) { return @(Get-Content -Path $EnvFile -Encoding UTF8) }
    return @()
}

function Tulis-Env($lines) {
    [System.IO.File]::WriteAllLines($EnvFile, [string[]]$lines, (New-Object System.Text.UTF8Encoding($false)))
}

function Hentikan-Proses($pola) {
    $procs = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object { $_.CommandLine -like $pola }
    foreach ($p in $procs) { Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }
    return @($procs).Count
}

# Muat ulang agent MikroTik: hentikan proses python agent; run_mikrotik.bat menyalakannya lagi
# (membaca kode & file env terbaru) dalam 10 detik. Kalau jadwal belum jalan, nyalakan.
function MuatUlang-Agent {
    $n = Hentikan-Proses '*mikrotik_agent*'
    $task = Get-ScheduledTask -TaskName 'Agent MikroTik' -ErrorAction SilentlyContinue
    if ($task -and $task.State -ne 'Running') { Start-ScheduledTask -TaskName 'Agent MikroTik' -ErrorAction SilentlyContinue }
    if ($n -gt 0 -or $task) { Ok 'Agent MikroTik dimuat ulang' }
    else { Peringatan 'Agent MikroTik belum terpasang sebagai jadwal. Jalankan PASANG_MIKROTIK.bat dulu.' }
}

function Daftar-Jadwal($nama, $bat) {
    $action = New-ScheduledTaskAction -Execute 'cmd.exe' -Argument "/c `"$bat`"" -WorkingDirectory (Split-Path $bat)
    $trigger = New-ScheduledTaskTrigger -AtStartup
    $principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType S4U -RunLevel Limited
    $settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries `
        -DontStopIfGoingOnBatteries -StartWhenAvailable -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
    Register-ScheduledTask -TaskName $nama -Action $action -Trigger $trigger -Principal $principal `
        -Settings $settings -Force -ErrorAction Stop | Out-Null
    Start-ScheduledTask -TaskName $nama -ErrorAction Stop
}

function Tanya($pesan, $default) {
    $jawab = Read-Host "$pesan [$default] (Enter = setuju)"
    if ([string]::IsNullOrWhiteSpace($jawab)) { return $default }
    $jawab = $jawab.Trim()
    if ($jawab -match '^(y|yes|ya|iya|ok|oke|betul|benar|setuju)$') { return $default }
    return $jawab
}
function TanyaIP($pesan, $default) {
    while ($true) {
        $ip = Tanya $pesan $default
        if ("$ip" -match '^(25[0-5]|2[0-4]\d|1?\d?\d)(\.(25[0-5]|2[0-4]\d|1?\d?\d)){3}$') { return $ip }
        Peringatan "  '$ip' bukan alamat IP. Contoh yang benar: 192.168.3.10  (atau tekan Enter saja)"
    }
}
function Acak($panjang, $huruf) {
    $chars = $huruf.ToCharArray()
    $bytes = New-Object byte[] $panjang
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    return -join ($bytes | ForEach-Object { $chars[$_ % $chars.Length] })
}
