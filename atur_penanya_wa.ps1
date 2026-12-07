# Atur nomor WhatsApp yang boleh bertanya ke bot (dipanggil oleh ATUR_PENANYA_WA.bat)
# - Nomor penerima alert (FONNTE_TARGET) selalu boleh bertanya.
# - Nomor tambahan HANYA boleh bertanya/cek (status, top, kuota, ping, cari).
# - Perintah atur bandwidth (#bw) tetap hanya untuk nomor pemilik (MIKROTIK_BW_ALLOWED).
. (Join-Path $PSScriptRoot 'mikrotik_helpers.ps1')
Set-Location -Path $Root
if (-not (Test-Path $EnvFile)) { Gagal 'File env belum ada. Jalankan PASANG_MIKROTIK.bat dulu.' }

function Normalisasi($teks) {
    $hasil = @()
    foreach ($n in ($teks -split ',')) {
        $n = $n -replace '[\s\-\+]', ''
        if (-not $n) { continue }
        if ($n -match '^0') { $n = '62' + $n.Substring(1) }
        $hasil += $n
    }
    return ,$hasil
}
function Nilai($lines, $kunci) {
    $l = $lines | Where-Object { $_ -match "^$kunci=" } | Select-Object -First 1
    if ($l) { return $l.Substring($kunci.Length + 1).Trim() }
    return ''
}

$lines = Baca-Env
$alert = Normalisasi (Nilai $lines 'FONNTE_TARGET')
$izinLama = Nilai $lines 'MIKROTIK_WA_ALLOWED'
$bwLama = Nilai $lines 'MIKROTIK_BW_ALLOWED'

Judul 'Nomor yang boleh bertanya ke bot WhatsApp'
if ($alert.Count -gt 0) { Info ('Penerima alert (selalu boleh bertanya): ' + ($alert -join ', ')) }
if ($izinLama) { Info ('Daftar sekarang: ' + $izinLama) }

# Kunci izin #bw ke nomor pemilik SEBELUM daftar penanya diubah,
# supaya nomor tambahan tidak ikut bisa mengatur bandwidth.
if (-not $bwLama) {
    $pemilik = if ($izinLama) { Normalisasi $izinLama } else { $alert }
    $bwLama = ($pemilik -join ',')
}

Write-Host ''
Write-Host 'Ketik nomor TAMBAHAN yang boleh bertanya. Beberapa nomor pisahkan dengan koma.'
Write-Host 'Contoh: 081372246963   atau   081372246963,085711112222'
Write-Host 'Nomor ini hanya bisa cek/bertanya. Tidak bisa mengatur bandwidth.' -ForegroundColor Yellow
while ($true) {
    $tambahan = Normalisasi (Read-Host 'Nomor tambahan')
    $salah = @($tambahan | Where-Object { $_ -notmatch '^\d{9,15}$' })
    if ($tambahan.Count -gt 0 -and $salah.Count -eq 0) { break }
    Peringatan '  Ketik angka saja, contoh: 081372246963'
}

$semua = @()
foreach ($n in ($alert + $tambahan)) { if ($semua -notcontains $n) { $semua += $n } }

$lines = @($lines | Where-Object { $_ -notmatch '^MIKROTIK_WA_ALLOWED=' -and $_ -notmatch '^MIKROTIK_BW_ALLOWED=' })
$lines += "MIKROTIK_WA_ALLOWED=$($semua -join ',')"
if ($bwLama) { $lines += "MIKROTIK_BW_ALLOWED=$bwLama" }
Tulis-Env $lines

Ok ('Boleh bertanya ke bot : ' + ($semua -join ', '))
if ($bwLama) { Ok ('Boleh atur bandwidth  : ' + $bwLama + '  (tidak berubah)') }

Judul 'Memuat ulang agent & bot'
MuatUlang-Agent
if ((Hentikan-Proses '*bot.js*') -gt 0) { Ok 'Bot WhatsApp dimuat ulang (aktif lagi dalam beberapa detik)' }
else { Peringatan 'Bot WhatsApp belum berjalan. Jalankan PASANG_TANYA_WA.bat dulu.' }

Write-Host ''
Write-Host 'Selesai. Minta pemilik nomor baru mengirim chat pribadi ke nomor bot:' -ForegroundColor Cyan
Write-Host '   menu      (daftar perintah)'
Write-Host '   status    (kondisi router & internet)'
Write-Host 'Kalau bot tidak membalas, lihat jendela/log bot: ada tulisan' -ForegroundColor Gray
Write-Host '"chat dari ... diabaikan" berisi kode pengirim. Kirim kode itu (bukan PIN) untuk dibantu.' -ForegroundColor Gray
