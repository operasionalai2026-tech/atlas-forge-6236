# ===========================================================================
#  Pemasangan agent MikroTik (dipanggil oleh PASANG_MIKROTIK.bat)
#  1. cari Python   2. pasang library   3. deteksi jaringan + buat perintah router
#  4. isi file env  5. uji koneksi      6. uji WhatsApp   7. jadwal otomatis
#  Aman dijalankan ulang.
# ===========================================================================
$ErrorActionPreference = 'Continue'
Set-Location -Path $PSScriptRoot
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch {}
$EnvFile = Join-Path $PSScriptRoot 'env'
$TaskName = 'Agent MikroTik'

function Judul($t) { Write-Host ''; Write-Host "==== $t ====" -ForegroundColor Cyan }
function Info($t) { Write-Host $t -ForegroundColor Gray }
function Ok($t) { Write-Host "OK  $t" -ForegroundColor Green }
function Gagal($t) { Write-Host ''; Write-Host "GAGAL: $t" -ForegroundColor Red; exit 1 }
function Tanya($pesan, $default) {
    $jawab = Read-Host "$pesan [$default] (Enter = setuju)"
    if ([string]::IsNullOrWhiteSpace($jawab)) { return $default }
    $jawab = $jawab.Trim()
    # "yes", "ya", "ok", "betul" dsb dianggap setuju dengan jawaban default
    if ($jawab -match '^(y|yes|ya|iya|ok|oke|betul|benar|setuju)$') { return $default }
    return $jawab
}
function IpValid($ip) {
    return ("$ip" -match '^(25[0-5]|2[0-4]\d|1?\d?\d)(\.(25[0-5]|2[0-4]\d|1?\d?\d)){3}$')
}
function TanyaIP($pesan, $default) {
    while ($true) {
        $ip = Tanya $pesan $default
        if (IpValid $ip) { return $ip }
        Write-Host "  '$ip' bukan alamat IP. Contoh yang benar: 192.168.1.1  (atau tekan Enter saja)" -ForegroundColor Yellow
        if (-not (IpValid $default)) { $default = '' }
    }
}
function TanyaAngka($pesan, $default) {
    while ($true) {
        $n = Tanya $pesan $default
        if ("$n" -match '^\d+$' -and [int]$n -gt 0) { return $n }
        Write-Host "  Isi dengan angka saja, contoh: $default" -ForegroundColor Yellow
    }
}
function YaTidak($pesan) {
    $j = Read-Host "$pesan (Y/n)"
    return ([string]::IsNullOrWhiteSpace($j) -or $j.Trim().ToLower().StartsWith('y'))
}
function Hitung-Subnet($ip, $prefix) {
    $o = @($ip.Split('.') | ForEach-Object { [int]$_ })
    for ($i = 0; $i -lt 4; $i++) {
        $bits = [Math]::Max(0, [Math]::Min(8, $prefix - 8 * $i))
        $mask = [int](256 - [Math]::Pow(2, 8 - $bits))
        $o[$i] = $o[$i] -band $mask
    }
    return "$($o -join '.')/$prefix"
}

Write-Host ''
Write-Host '  PEMASANGAN AGENT AI PEMANTAU MIKROTIK' -ForegroundColor Yellow
Write-Host '  Tekan Enter untuk memakai jawaban default di dalam [kurung].' -ForegroundColor Yellow

# --- 1. Python ---
Judul 'Langkah 1/7: Mencari Python'
$py = $null
if ($env:PYTHON_EXE -and (Test-Path $env:PYTHON_EXE)) { $py = $env:PYTHON_EXE }
if (-not $py) {
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source -notlike '*WindowsApps*') { $py = $cmd.Source }
}
if (-not $py) {
    $found = Get-ChildItem -Path "$env:LOCALAPPDATA\Programs\Python\Python3*\python.exe", "$env:ProgramFiles\Python3*\python.exe" -ErrorAction SilentlyContinue |
        Sort-Object FullName -Descending | Select-Object -First 1
    if ($found) { $py = $found.FullName }
}
if (-not $py) {
    Gagal 'Python belum terpasang. Install dari https://www.python.org/downloads/ (centang "Add Python to PATH"), lalu klik PASANG_MIKROTIK.bat lagi.'
}
$verOk = & $py -c "import sys; print(sys.version_info >= (3, 10))"
if ("$verOk".Trim() -ne 'True') { Gagal "Python di $py terlalu lama. Butuh Python 3.10 atau lebih baru." }
Ok "Python: $py"

# --- 2. Library ---
Judul 'Langkah 2/7: Memasang library (butuh internet, 1-2 menit)'
& $py -m pip install --disable-pip-version-check -q -r requirements.txt
if ($LASTEXITCODE -ne 0) { Gagal 'Pemasangan library gagal. Cek koneksi internet, lalu ulangi.' }
Ok 'Library terpasang'

# --- 3. Jaringan + perintah router ---
Judul 'Langkah 3/7: Mendeteksi jaringan'
$pcIp = ''; $prefix = 24; $gw = '192.168.88.1'
$net = Get-NetIPConfiguration -ErrorAction SilentlyContinue |
    Where-Object { $_.IPv4DefaultGateway -and $_.NetAdapter.Status -eq 'Up' } | Select-Object -First 1
if ($net) {
    $pcIp = @($net.IPv4Address)[0].IPAddress
    $prefix = [int]@($net.IPv4Address)[0].PrefixLength
    $gw = @($net.IPv4DefaultGateway)[0].NextHop
}
$routerIp = TanyaIP 'IP router MikroTik' $gw
$pcIp = TanyaIP 'IP komputer ini' $pcIp
$subnet = Hitung-Subnet $pcIp $prefix

$chars = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789'.ToCharArray()
$bytes = New-Object byte[] 20
[System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
$pw = -join ($bytes | ForEach-Object { $chars[$_ % $chars.Length] })

$rsc = @"
/ip service set api disabled=no address=$subnet
:if ([:len [/user group find name=monitor]] = 0) do={/user group add name=monitor policy=read,api,test}
:if ([:len [/user find name=ai-monitor]] = 0) do={/user add name=ai-monitor group=monitor password=$pw address=$pcIp/32} else={/user set [find name=ai-monitor] group=monitor password=$pw address=$pcIp/32}
"@
$rscFile = Join-Path $PSScriptRoot 'perintah_router.txt'
Set-Content -Path $rscFile -Value $rsc -Encoding ASCII
try { Set-Clipboard -Value $rsc } catch {}

Write-Host ''
Write-Host 'Perintah untuk router SUDAH DISALIN (copy) otomatis. Sekarang:' -ForegroundColor Yellow
Write-Host '  1. Buka Winbox, login ke router'
Write-Host '  2. Klik menu "New Terminal"'
Write-Host '  3. Klik kanan di jendela terminal > Paste (atau Ctrl+V), lalu tekan Enter'
Write-Host ''
Info 'Isi perintah (juga tersimpan di perintah_router.txt):'
Write-Host $rsc -ForegroundColor DarkGray
Read-Host 'Kalau sudah ditempel di Winbox, tekan Enter di sini untuk lanjut'

# --- 4. File env ---
Judul 'Langkah 4/7: Pengaturan'
$wan = Tanya 'Nama port internet (WAN) di router' 'ether1'
$speed = TanyaAngka 'Kecepatan paket internet dari ISP (Mbps)' '100'

$lines = @()
if (Test-Path $EnvFile) { $lines = @(Get-Content -Path $EnvFile -Encoding UTF8) }
$oldKey = ''
$m = $lines | Where-Object { $_ -match '^ANTHROPIC_API_KEY=(.+)$' } | Select-Object -First 1
if ($m) { $oldKey = $m.Substring('ANTHROPIC_API_KEY='.Length).Trim() }

Write-Host ''
Info 'API key Claude untuk analisis AI (buat di https://platform.claude.com > API Keys).'
if ($oldKey) { Info 'API key lama sudah ada. Kosongkan (Enter) untuk tetap memakainya.' }
else { Info 'Kosongkan (Enter) kalau belum punya: agent tetap kirim alert, hanya tanpa analisis AI.' }
while ($true) {
    $sec = Read-Host 'Tempel API key (tidak terlihat saat diketik, Enter = lewati)' -AsSecureString
    $key = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec)).Trim()
    if (-not $key -or $key.StartsWith('sk-ant-')) { break }
    Write-Host '  Itu bukan API key Claude (harus diawali sk-ant-). Tempel ulang, atau tekan Enter untuk lewati.' -ForegroundColor Yellow
}
if (-not $key) { $key = $oldKey }

$hapus = '^(MIKROTIK_HOST|MIKROTIK_USER|MIKROTIK_PASSWORD|MIKROTIK_WAN_CAPACITY|MIKROTIK_AI|ANTHROPIC_API_KEY)='
$penanda = '# -- Agent MikroTik (diisi otomatis oleh PASANG_MIKROTIK.bat) --'
$lines = @($lines | Where-Object { $_ -notmatch $hapus -and $_ -ne $penanda })
$lines += $penanda
$lines += "MIKROTIK_HOST=$routerIp"
$lines += 'MIKROTIK_USER=ai-monitor'
$lines += "MIKROTIK_PASSWORD=$pw"
$lines += "MIKROTIK_WAN_CAPACITY=${wan}:$speed"
if ($key) { $lines += "ANTHROPIC_API_KEY=$key" } else { $lines += 'MIKROTIK_AI=0' }
# WhatsApp: tanya token Fonnte kalau belum ada pengaturan WA sama sekali
$adaWa = $lines | Where-Object { $_ -match '^(FONNTE_TOKEN|WA_GROUP_ID)=.+' }
if (-not $adaWa) {
    Write-Host ''
    Info 'Notifikasi WhatsApp memakai Fonnte (daftar gratis di https://fonnte.com, sambungkan nomor WA,'
    Info 'lalu salin token dari menu Device). Kosongkan (Enter) untuk mengisi nanti.'
    $fToken = ''
    while ($true) {
        $fToken = (Read-Host 'Tempel token Fonnte (Enter = isi nanti)').Trim()
        if (-not $fToken -or ($fToken.Length -ge 10 -and $fToken -notmatch '\s')) { break }
        Write-Host '  Itu bukan token. Token Fonnte berupa deretan huruf/angka acak dari menu Device di fonnte.com.' -ForegroundColor Yellow
    }
    if ($fToken) {
        while ($true) {
            $fTarget = ((Read-Host 'Nomor WhatsApp penerima alert (contoh 081234567890)') -replace '[\s\-\+]', '')
            if ($fTarget -match '^0') { $fTarget = '62' + $fTarget.Substring(1) }
            if ($fTarget -match '^\d{9,15}$') { break }
            Write-Host '  Nomor tidak valid. Ketik angka saja, contoh: 081234567890' -ForegroundColor Yellow
        }
        $lines = @($lines | Where-Object { $_ -notmatch '^(FONNTE_TOKEN|FONNTE_TARGET)=' })
        $lines += "FONNTE_TOKEN=$fToken"
        $lines += "FONNTE_TARGET=$fTarget"
    } else {
        Info 'WhatsApp belum diatur: alert hanya tercatat di log sampai token Fonnte diisi (jalankan installer lagi).'
    }
}
[System.IO.File]::WriteAllLines($EnvFile, [string[]]$lines, (New-Object System.Text.UTF8Encoding($false)))
Ok 'File env diperbarui'
if (-not $key) { Info 'Analisis AI dimatikan. Jalankan installer ini lagi kapan saja untuk menambahkan API key.' }

# --- 5. Uji koneksi ---
Judul 'Langkah 5/7: Menguji koneksi ke router'
while ($true) {
    $out = & $py -m mikrotik_agent --test 2>&1 | ForEach-Object { "$_" }
    $code = $LASTEXITCODE
    $out | Select-Object -Last 8 | ForEach-Object { Write-Host $_ }
    if ($code -eq 0) { Ok 'Router berhasil dihubungi'; break }
    Write-Host ''
    Write-Host 'Router belum bisa dihubungi. Penyebab yang paling sering:' -ForegroundColor Yellow
    Write-Host '  - Perintah di Langkah 3 belum ditempel/di-Enter di Winbox Terminal'
    Write-Host '  - IP router atau IP komputer salah (jalankan installer ini lagi)'
    Write-Host '  - Komputer ini tidak satu jaringan dengan router'
    if (-not (YaTidak 'Coba lagi?')) { Gagal 'Uji koneksi tidak berhasil. Kirim tulisan di atas ke Claude untuk dibantu.' }
}

# --- 6. Uji WhatsApp ---
Judul 'Langkah 6/7: Uji kirim WhatsApp'
if (YaTidak 'Kirim laporan uji ke WhatsApp sekarang?') {
    & $py -m mikrotik_agent --report 2>&1 | Select-Object -Last 5 | ForEach-Object { Write-Host "$_" }
    Info 'Cek WhatsApp Anda. Kalau tidak masuk, jalankan installer lagi dan periksa token Fonnte serta nomor tujuan.'
}

# --- 7. Jadwal otomatis ---
Judul 'Langkah 7/7: Menjalankan agent otomatis 24 jam'
$bat = Join-Path $PSScriptRoot 'run_mikrotik.bat'
try {
    $old = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if ($old) { Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue }
    $action = New-ScheduledTaskAction -Execute 'cmd.exe' -Argument "/c set `"PYTHON_EXE=$py`" && `"$bat`"" -WorkingDirectory $PSScriptRoot
    $trigger = New-ScheduledTaskTrigger -AtStartup
    $principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType S4U -RunLevel Limited
    $settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries `
        -DontStopIfGoingOnBatteries -StartWhenAvailable -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Principal $principal `
        -Settings $settings -Force -ErrorAction Stop | Out-Null
    Start-ScheduledTask -TaskName $TaskName -ErrorAction Stop
    Ok "Jadwal '$TaskName' dibuat: agent jalan sekarang dan otomatis setiap komputer menyala"
} catch {
    Write-Host "Jadwal otomatis gagal dibuat: $($_.Exception.Message)" -ForegroundColor Yellow
    Info 'Sebagai gantinya, klik dua kali run_mikrotik.bat dan biarkan jendelanya terbuka.'
    exit 1
}

Info 'Menunggu polling pertama (sekitar 1 menit)...'
Start-Sleep -Seconds 75
$log = Join-Path $PSScriptRoot ("logs\mikrotik_{0:yyyy-MM-dd}.log" -f (Get-Date))
if (Test-Path $log) {
    Get-Content -Path $log -Encoding UTF8 -Tail 3 | ForEach-Object { Write-Host $_ }
}

Write-Host ''
Write-Host '  SELESAI! Agent sudah berjalan di latar belakang.' -ForegroundColor Green
Write-Host '  - Cek status kapan saja: klik dua kali STATUS_MIKROTIK.bat'
Write-Host '  - Uji gangguan: cabut kabel salah satu port router yang terpakai,'
Write-Host '    dalam 2-3 menit akan masuk WhatsApp. Pasang lagi: pesan "Pulih".'
