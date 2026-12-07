@echo off
REM Ganti nomor WhatsApp penerima alert - cukup klik dua kali.
net session >nul 2>&1
if %errorlevel% neq 0 (
    powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    exit /b
)
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0ganti_nomor_wa.ps1"
echo.
pause
