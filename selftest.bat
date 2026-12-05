@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Run build.bat first - it installs the packages.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" main.py --selftest
pause
