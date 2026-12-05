@echo off
setlocal
rem ===== L540: double-click this file to update + build + send the ZIP (cloud folder / USB) =====
rem git pull can change this very file while it runs, so run a temp copy instead.
if /i not "%~1"=="--from-temp" (
  copy /y "%~f0" "%TEMP%\gg_update_build.bat" >nul
  "%TEMP%\gg_update_build.bat" --from-temp "%~dp0"
  exit /b
)
cd /d "%~2"
title GateGuard - update and build

echo ==========================================================
echo   [1/3] Download the latest code (git pull)
echo ==========================================================
git pull
if errorlevel 1 (
  echo [ERROR] git pull failed. Check the internet connection.
  pause
  exit /b 1
)

echo.
echo ==========================================================
echo   [2/3] Build GateGuard.exe (build.bat)
echo ==========================================================
call build.bat nopause
if errorlevel 1 (
  echo [ERROR] Build failed. See the messages above.
  pause
  exit /b 1
)

echo.
echo ==========================================================
echo   [3/3] Send GateGuard.zip (cloud folder / USB)
echo ==========================================================
powershell -NoProfile -ExecutionPolicy Bypass -File "tools\copy_to_usb.ps1"
echo.
echo Done. On the Victus, press the [Update] button in GateGuard.
pause
