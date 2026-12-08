# Pilih grup WhatsApp yang ikut menerima info gangguan jaringan (dipanggil oleh ATUR_GRUP_ALERT.bat)
# Pesan dikirim oleh nomor BOT, jadi nomor bot harus sudah menjadi anggota grup tersebut.
. (Join-Path $PSScriptRoot 'mikrotik_helpers.ps1')
Set-Location -Path $Root
if (-not (Test-Path $EnvFile)) { Gagal 'File env belum ada. Jalankan PASANG_MIKROTIK.bat dulu.' }
$Bot = 'http://127.0.0.1:4001'

Judul 'Langkah 1/3: Cek bot WhatsApp'
try { $h = Invoke-RestMethod -Uri "$Bot/health" -TimeoutSec 5 } catch { $h = $null }
if (-not $h) { Gagal 'Bot WhatsApp tidak berjalan. Jalankan PASANG_TANYA_WA.bat dulu.' }
if (-not $h.connected) { Gagal 'Bot WhatsApp belum tersambung ke WhatsApp. Jalankan PASANG_TANYA_WA.bat dan scan QR.' }
Ok 'Bot WhatsApp tersambung'

Judul 'Langkah 2/3: Pilih grup'
try { $grup = @((Invoke-RestMethod -Uri "$Bot/groups" -TimeoutSec 20).groups) } catch { $grup = @() }
$grup = @($grup | Where-Object { $_ -and $_.id } | Sort-Object name)
if ($grup.Count -eq 0) {
    Gagal 'Nomor bot belum menjadi anggota grup mana pun. Masukkan nomor bot ke grup WhatsApp, lalu jalankan file ini lagi.'
}
Info 'Grup yang diikuti nomor bot:'
for ($i = 0; $i -lt $grup.Count; $i++) {
    Write-Host ("  [{0}] {1}  ({2} anggota)" -f ($i + 1), $grup[$i].name, $grup[$i].participants)
}
Write-Host '  [0] Matikan kiriman ke grup'
while ($true) {
    $p = (Read-Host 'Ketik nomor pilihan').Trim()
    if ($p -match '^\d+$' -and [int]$p -ge 0 -and [int]$p -le $grup.Count) { break }
    Peringatan "  Ketik angka 0 sampai $($grup.Count)."
}

$lines = @(Baca-Env | Where-Object { $_ -notmatch '^MIKROTIK_WA_ALERT_GROUP=' -and $_ -notmatch '^MIKROTIK_WA_ALERT_GROUP_LEVEL=' })
if ([int]$p -eq 0) {
    Tulis-Env $lines
    Ok 'Kiriman info gangguan ke grup dimatikan.'
    MuatUlang-Agent
    exit 0
}
$pilih = $grup[[int]$p - 1]

Write-Host ''
Write-Host 'Info apa yang dikirim ke grup?'
Write-Host '  [1] Hanya gangguan besar: internet putus, router mati, link utama putus (disarankan)'
Write-Host '  [2] Semua peringatan: termasuk CPU tinggi, ping jelek, bandwidth penuh'
$lv = (Read-Host 'Pilihan [1]').Trim()
$level = if ($lv -eq '2') { 'semua' } else { 'kritis' }

Judul 'Langkah 3/3: Kirim pesan uji ke grup'
$pesan = "Tes dari bot jaringan: grup ini akan menerima info bila jaringan sedang gangguan, dan kabar saat sudah normal kembali."
$body = [System.Text.Encoding]::UTF8.GetBytes((@{ to = $pilih.id; message = $pesan } | ConvertTo-Json -Compress))
try {
    Invoke-RestMethod -Uri "$Bot/send" -Method Post -Body $body -ContentType 'application/json; charset=utf-8' -TimeoutSec 20 | Out-Null
    Ok ("Pesan uji terkirim ke grup: " + $pilih.name)
} catch {
    Peringatan ("Pesan uji gagal terkirim: " + $_.Exception.Message)
    if (-not (YaTidak 'Tetap simpan grup ini?')) { exit 1 }
}

$lines += "MIKROTIK_WA_ALERT_GROUP=$($pilih.id)"
$lines += "MIKROTIK_WA_ALERT_GROUP_LEVEL=$level"
Tulis-Env $lines
Ok ("Grup penerima info gangguan: " + $pilih.name + "  (level: " + $level + ")")
MuatUlang-Agent

Write-Host ''
Write-Host 'Selesai.' -ForegroundColor Cyan
Write-Host 'Catatan: kalau internet kantor putus total, WhatsApp dari komputer ini juga ikut putus.' -ForegroundColor Yellow
Write-Host 'Pesan gangguan disimpan dulu, lalu terkirim ke grup begitu internet kembali, bersama kabar pulihnya.' -ForegroundColor Yellow
