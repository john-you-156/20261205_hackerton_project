@echo off
setlocal
cd /d "%~dp0"
if not exist "dist\GateGuard\GateGuard.exe" (
  echo [ERROR] dist\GateGuard\GateGuard.exe not found. Run build.bat first.
  if /i not "%~1"=="nopause" pause
  exit /b 1
)
if not exist "dist\GateGuard\run_demo.bat" (
  > "dist\GateGuard\run_demo.bat" echo @start "" "%%~dp0GateGuard.exe" --demo
)
if exist "dist\GateGuard.zip" del /f /q "dist\GateGuard.zip"
echo.
echo [ZIP] Packing dist\GateGuard.zip ...
where tar >nul 2>nul
if errorlevel 1 goto :fallback
tar -a -c -f "dist\GateGuard.zip" -C dist GateGuard
if errorlevel 1 if exist "dist\GateGuard.zip" del /f /q "dist\GateGuard.zip"
:fallback
if not exist "dist\GateGuard.zip" (
  echo        tar not available - trying PowerShell, this can take a few minutes ...
  powershell -NoProfile -Command "Compress-Archive -Path 'dist\GateGuard' -DestinationPath 'dist\GateGuard.zip' -Force"
)
if exist "dist\GateGuard.zip" (
  echo [ZIP] OK: %CD%\dist\GateGuard.zip
  if not defined GG_QUIET start "" explorer /select,"%CD%\dist\GateGuard.zip"
  set "RC=0"
) else (
  echo [ZIP] Failed. Copy the whole folder dist\GateGuard to the Victus instead - it works the same.
  set "RC=1"
)
if /i not "%~1"=="nopause" pause
exit /b %RC%
