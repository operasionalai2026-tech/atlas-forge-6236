@echo off
REM ==========================================================================
REM  Pemasang agent MikroTik - cukup KLIK DUA KALI file ini.
REM  Akan meminta izin Administrator (untuk membuat jadwal otomatis).
REM ==========================================================================
net session >nul 2>&1
if %errorlevel% neq 0 (
    echo Meminta izin Administrator...
    powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    exit /b
)
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup_mikrotik.ps1"
echo.
pause
