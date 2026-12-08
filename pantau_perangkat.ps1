# Tambah/hapus perangkat yang dipantau hidup-matinya (AP TP-Link, switch, server, CCTV).
# Dipanggil oleh PANTAU_PERANGKAT.bat. Agent mem-ping perangkat ini DARI router tiap menit;
# kalau 2 kali berturut-turut tidak membalas, alert WhatsApp dikirim (juga ke grup gangguan).
. (Join-Path $PSScriptRoot 'mikrotik_helpers.ps1')
Set-Location -Path $Root
if (-not (Test-Path $EnvFile)) { Gagal 'File env belum ada. Jalankan PASANG_MIKROTIK.bat dulu.' }
$py = Cari-Python
$env:PYTHONIOENCODING = 'utf-8'
if (-not $py) { Gagal 'Python tidak ditemukan. Jalankan PASANG_MIKROTIK.bat dulu.' }

function Baca-Daftar {
    $d = [ordered]@{}
    $l = Baca-Env | Where-Object { $_ -match '^MIKROTIK_DEVICES=' } | Select-Object -First 1
    if ($l) {
        foreach ($part in ($l.Substring('MIKROTIK_DEVICES='.Length) -split ';')) {
            $i = $part.LastIndexOf('=')
            if ($i -gt 0) { $d[$part.Substring(0, $i).Trim()] = $part.Substring($i + 1).Trim() }
        }
    }
    return $d
}
function Simpan-Daftar($d) {
    $lines = @(Baca-Env | Where-Object { $_ -notmatch '^MIKROTIK_DEVICES=' })
    if ($d.Count -gt 0) {
        $isi = ($d.Keys | ForEach-Object { "$_=$($d[$_])" }) -join ';'
        $lines += "MIKROTIK_DEVICES=$isi"
    }
    Tulis-Env $lines
}
function Tampil($d) {
    Write-Host ''
    if ($d.Count -eq 0) { Info 'Belum ada perangkat yang dipantau.'; return }
    Info 'Perangkat yang dipantau sekarang:'
    $n = 1
    foreach ($k in $d.Keys) { Write-Host ("  [{0}] {1}  ({2})" -f $n, $k, $d[$k]); $n++ }
}

$daftar = Baca-Daftar
$ubah = $false
while ($true) {
    Judul 'Pantau perangkat (TP-Link, switch, server, CCTV)'
    Tampil $daftar
    Write-Host ''
    Write-Host '  [1] Tambah perangkat'
    Write-Host '  [2] Hapus perangkat'
    Write-Host '  [3] Tambah banyak server/PC sekaligus (rentang IP, contoh 192.168.3.5 - 10)'
    Write-Host '  [0] Selesai'
    $m = (Read-Host 'Pilihan').Trim()

    if ($m -eq '1') {
        $kata = (Read-Host 'Cari IP-nya di router? Ketik sebagian nama, contoh: tp atau BVR (Enter = lewati)').Trim()
        $saran = ''
        if ($kata) {
            $hasil = @(& $py -m mikrotik_agent --cari $kata 2>$null)
            if ($hasil.Count -gt 0) {
                Info 'Ditemukan di DHCP router (IP | nama | MAC | status):'
                $hasil | Select-Object -First 15 | ForEach-Object { Write-Host "  $_" }
                $saran = ($hasil[0] -split '\|')[0]
            } else {
                Peringatan '  Tidak ditemukan. TP-Link mungkin memakai IP statis. Cek IP-nya di stiker alat atau halaman pengaturannya.'
            }
        }
        $nama = ''
        while (-not $nama) {
            $nama = (Tanya 'Nama perangkat' 'BVR LT 1').Trim()
            if ($nama -match '[;=]') { Peringatan '  Nama tidak boleh berisi ; atau ='; $nama = '' }
        }
        if (-not $saran) { $saran = '192.168.3.' }
        $ip = TanyaIP "IP $nama" $saran
        Info 'Cara cek: Enter = ping (AP/switch/CCTV). Untuk server/PC Windows ketik 3389 (port Remote Desktop).'
        $port = (Read-Host 'Port (Enter = ping)').Trim()
        if ($port -match '^\d{1,5}$') { $ip = "${ip}:$port" }
        Info "Mengetes $ip ..."
        & $py -m mikrotik_agent --ping $ip
        if ($LASTEXITCODE -eq 0) {
            Ok "$nama membalas"
        } else {
            Peringatan "$nama TIDAK membalas. Bisa karena IP salah, alat mati, ping diblokir, atau layanan di port itu belum aktif."
            if (-not (YaTidak 'Tetap tambahkan? (agent akan mengira alat ini mati sampai bisa dihubungi)')) { continue }
        }
        $daftar[$nama] = $ip
        $ubah = $true
        Ok "$nama ($ip) ditambahkan"
    }
    elseif ($m -eq '2') {
        if ($daftar.Count -eq 0) { continue }
        $p = (Read-Host 'Nomor perangkat yang dihapus').Trim()
        $keys = @($daftar.Keys)
        if ($p -match '^\d+$' -and [int]$p -ge 1 -and [int]$p -le $keys.Count) {
            $k = $keys[[int]$p - 1]
            $daftar.Remove($k)
            $ubah = $true
            Ok "$k dihapus dari pemantauan"
        } else { Peringatan '  Nomor tidak ada di daftar.' }
    }
    elseif ($m -eq '3') {
        $awal = TanyaIP 'IP pertama' '192.168.3.5'
        $oktet = $awal.Split('.')
        $akhir = 0
        while ($true) {
            $a = (Tanya "Angka terakhir IP penutup (contoh 10 untuk $($oktet[0]).$($oktet[1]).$($oktet[2]).10)" '10').Trim()
            if ($a -match '^\d{1,3}$' -and [int]$a -ge [int]$oktet[3] -and [int]$a -le 254) { $akhir = [int]$a; break }
            Peringatan "  Ketik angka antara $($oktet[3]) dan 254."
        }
        $awalan = (Tanya 'Awalan nama' 'Server').Trim()
        if ($awalan -match '[;=]') { $awalan = 'Server' }
        $port = (Tanya 'Port yang dicek (3389 = Remote Desktop Windows, ketik ping untuk ping)' '3389').Trim()
        for ($i = [int]$oktet[3]; $i -le $akhir; $i++) {
            $ip = "$($oktet[0]).$($oktet[1]).$($oktet[2]).$i"
            $target = if ($port -match '^\d{1,5}$') { "${ip}:$port" } else { $ip }
            $nama = "$awalan $i"
            & $py -m mikrotik_agent --ping $target | Out-Null
            if ($LASTEXITCODE -eq 0) { Ok "$nama ($target) membalas" }
            else { Peringatan "$nama ($target) TIDAK membalas - tetap ditambahkan, cek server ini." }
            $daftar[$nama] = $target
            $ubah = $true
        }
        Info 'Nama bisa diganti nanti: hapus lalu tambah lagi dengan nama yang Anda mau.'
    }
    elseif ($m -eq '0' -or $m -eq '') { break }
}

if ($ubah) {
    Simpan-Daftar $daftar
    Ok 'Daftar disimpan'
    MuatUlang-Agent
    Write-Host ''
    Write-Host 'Selesai. Kalau perangkat mati 2 menit berturut-turut, alert WhatsApp dikirim.' -ForegroundColor Cyan
    Write-Host 'Coba juga tanya ke bot, contoh:  BVR LT 1 gimana?' -ForegroundColor Cyan
}
