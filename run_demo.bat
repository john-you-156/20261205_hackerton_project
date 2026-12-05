@echo off
cd /d "%~dp0"
if exist "dist\GateGuard\GateGuard.exe" (
  start "" "dist\GateGuard\GateGuard.exe" --demo
  exit /b 0
)
if not exist ".venv\Scripts\pythonw.exe" (
  echo Run build.bat first - it installs the packages.
  pause
  exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" main.py --demo
