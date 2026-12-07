@echo off
REM Agent pemantau MikroTik - jalan terus, auto-restart kalau proses berhenti.
REM Daftarkan di Task Scheduler: trigger "At log on" (atau "At startup"), action = file ini.
REM Set PYTHON_EXE kalau python tidak ada di PATH.
cd /d "%~dp0"
if "%PYTHON_EXE%"=="" set PYTHON_EXE=python
:loop
echo [%date% %time%] Menjalankan agent MikroTik...
"%PYTHON_EXE%" -m mikrotik_agent --loop
echo [%date% %time%] Agent berhenti (exit code %errorlevel%) - restart dalam 10 detik...
timeout /t 10 /nobreak >nul
goto loop
