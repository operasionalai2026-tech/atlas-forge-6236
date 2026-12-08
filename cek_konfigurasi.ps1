# Ringkasan konfigurasi router + cek keamanan (dipanggil oleh CEK_KONFIGURASI.bat). HANYA MEMBACA.
. (Join-Path $PSScriptRoot 'mikrotik_helpers.ps1')
Set-Location -Path $Root
$py = Cari-Python
if (-not $py) { Gagal 'Python tidak ditemukan. Jalankan PASANG_MIKROTIK.bat dulu.' }
$env:PYTHONIOENCODING = 'utf-8'
Judul 'Membaca konfigurasi router (hanya membaca, tidak mengubah apa pun)'
& $py -m mikrotik_agent --audit | Out-Null
$file = Join-Path $Root 'laporan_konfigurasi.txt'
if ($LASTEXITCODE -ne 0 -or -not (Test-Path $file)) { Gagal 'Gagal membaca router. Jalankan STATUS_MIKROTIK.bat untuk mengecek koneksi.' }
Ok "Laporan dibuat: $file"
Info 'Password TIDAK ikut di laporan. Nama user PPPoE disamarkan.'
Start-Process notepad.exe $file
