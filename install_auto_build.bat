@echo off
setlocal
rem ===== L540 (one time): build automatically every 10 minutes when new code arrives =====
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
  echo Run build.bat or update_build.bat once first.
  pause
  exit /b 1
)
powershell -NoProfile -ExecutionPolicy Bypass -File "tools\install_auto_build.ps1"
pause
