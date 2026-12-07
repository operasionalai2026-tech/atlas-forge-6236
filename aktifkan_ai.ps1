# Aktifkan analisis AI (Claude) untuk agent MikroTik - dipanggil oleh AKTIFKAN_AI.bat
. (Join-Path $PSScriptRoot 'mikrotik_helpers.ps1')
Set-Location -Path $Root

Write-Host ''
Write-Host '  AKTIFKAN ANALISIS AI (CLAUDE)' -ForegroundColor Yellow
Info 'Dengan AI: setiap alert berisi penjelasan penyebab + langkah perbaikan,'
Info 'laporan harian berisi ringkasan, dan bot WhatsApp bisa menjawab pertanyaan bebas.'

$py = Cari-Python
if (-not $py) { Gagal 'Python tidak ditemukan. Jalankan PASANG_MIKROTIK.bat dulu.' }
if (-not (Test-Path $EnvFile)) { Gagal 'File env belum ada. Jalankan PASANG_MIKROTIK.bat dulu.' }

Judul 'Langkah 1/3: Memastikan library terbaru'
& $py -m pip install --disable-pip-version-check -q -r requirements.txt
if ($LASTEXITCODE -ne 0) { Gagal 'Pemasangan library gagal. Cek koneksi internet.' }
Ok 'Library siap'

Judul 'Langkah 2/3: API key'
Info 'Buat API key di https://platform.claude.com  (menu API Keys > Create Key),'
Info 'isi saldo/kredit di menu Billing, lalu salin key-nya (diawali sk-ant-).'
while ($true) {
    $sec = Read-Host 'Tempel API key (tidak terlihat saat diketik)' -AsSecureString
    $key = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec)).Trim()
    if ($key.StartsWith('sk-ant-')) { break }
    if (-not $key) { Gagal 'API key kosong. Jalankan file ini lagi setelah punya API key.' }
    Peringatan '  Itu bukan API key Claude (harus diawali sk-ant-). Coba tempel lagi.'
}
$lines = @(Baca-Env | Where-Object { $_ -notmatch '^(ANTHROPIC_API_KEY|MIKROTIK_AI)=' })
$lines += "ANTHROPIC_API_KEY=$key"
Tulis-Env $lines
Ok 'API key disimpan di file env'

Judul 'Langkah 3/3: Menguji AI'
& $py -c "import sys, logging; logging.basicConfig(level=logging.WARNING); from mikrotik_agent import ai; r = ai._ask('Kamu asisten.', 'Balas hanya dengan kata: SIAP'); print('Jawaban AI:', r); sys.exit(0 if r else 1)"
if ($LASTEXITCODE -ne 0) {
    Peringatan 'AI belum bisa dipakai. Penyebab umum: key salah/dihapus, atau saldo (Billing) di platform.claude.com masih kosong.'
    Gagal 'Perbaiki lalu jalankan AKTIFKAN_AI.bat lagi.'
}
Ok 'AI berfungsi'
MuatUlang-Agent

if (YaTidak 'Coba tanya kondisi jaringan ke AI sekarang?') {
    Info 'Sedang mengecek router (bisa 20-60 detik)...'
    & $py -m mikrotik_agent --ask 'Bagaimana kondisi jaringan sekarang? Jawab singkat.'
}
Write-Host ''
Write-Host '  SELESAI! Analisis AI aktif.' -ForegroundColor Green
