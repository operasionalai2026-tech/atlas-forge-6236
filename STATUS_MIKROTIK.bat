@echo off
REM Tampilkan status agent MikroTik + 15 baris log terakhir.
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$t = Get-ScheduledTask -TaskName 'Agent MikroTik' -ErrorAction SilentlyContinue;" ^
  "if ($t) { Write-Host ('Status jadwal: ' + $t.State) -ForegroundColor Cyan } else { Write-Host 'Jadwal belum dibuat. Jalankan PASANG_MIKROTIK.bat' -ForegroundColor Yellow };" ^
  "$b = Get-ScheduledTask -TaskName 'WhatsApp Bot MikroTik' -ErrorAction SilentlyContinue; if ($b) { Write-Host ('Status bot WhatsApp: ' + $b.State) -ForegroundColor Cyan };" ^
  "$f = Get-ChildItem logs\mikrotik_*.log -ErrorAction SilentlyContinue | Sort-Object Name | Select-Object -Last 1;" ^
  "if ($f) { Write-Host ('Log: ' + $f.Name); Get-Content $f.FullName -Encoding UTF8 -Tail 15 } else { Write-Host 'Belum ada log.' }"
echo.
pause
