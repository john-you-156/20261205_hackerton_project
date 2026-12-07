@echo off
setlocal
cd /d "%~dp0"
title GateGuard build (L540)

echo ==========================================================
echo   GateGuard - build on this PC (Windows 10/11, 64-bit)
echo ==========================================================

set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY (
  where python >nul 2>nul && set "PY=python"
)
if not defined PY (
  echo [ERROR] Python not found.
  echo         Install Python 3.11 64-bit from https://www.python.org
  echo         and check "Add python.exe to PATH" during setup.
  pause
  exit /b 1
)

%PY% -c "import sys; assert sys.version_info >= (3, 9) and sys.maxsize > 2**32, 'Need 64-bit Python 3.9+'; print('Python', sys.version)"
if errorlevel 1 (
  pause
  exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
  echo.
  echo [1/4] Creating virtual environment .venv ...
  %PY% -m venv .venv
  if errorlevel 1 (
    pause
    exit /b 1
  )
)
set "VPY=.venv\Scripts\python.exe"
rem "fast" (auto build): skip the self-test here (auto_build.py runs it alongside) and reuse the PyInstaller cache
set "FAST="
if /i "%~2"=="fast" set "FAST=1"
set "CLEAN=--clean"
if defined FAST set "CLEAN="

echo.
"%VPY%" tools\req_stamp.py check
if not errorlevel 1 goto :packages_ok
echo [2/4] Installing packages (first time takes a few minutes) ...
"%VPY%" -m pip install --upgrade pip
"%VPY%" -m pip install -r requirements.txt pyinstaller
if errorlevel 1 (
  echo [ERROR] pip install failed. Check the internet connection.
  if /i not "%~1"=="nopause" pause
  exit /b 1
)
"%VPY%" tools\req_stamp.py write
goto :packages_done
:packages_ok
echo [2/4] Packages unchanged - skipped
:packages_done

echo.
if defined FAST goto :skip_selftest
echo [3/4] Self-test with a synthetic gate video (no camera needed) ...
"%VPY%" main.py --selftest
if errorlevel 1 echo [WARN] Self-test reported a problem. See the messages above.
:skip_selftest

echo.
echo [4/4] Building GateGuard.exe ...
"%VPY%" -m PyInstaller --noconfirm %CLEAN% --windowed --name GateGuard ^
  --add-data "assets;assets" --hidden-import PIL._tkinter_finder main.py
if errorlevel 1 (
  echo [ERROR] Build failed.
  pause
  exit /b 1
)

if exist "models\yolov8n.onnx" (
  if not exist "dist\GateGuard\models" mkdir "dist\GateGuard\models"
  copy /y "models\yolov8n.onnx" "dist\GateGuard\models\" >nul
)
if exist "models\face_detection_yunet_2023mar.onnx" (
  if not exist "dist\GateGuard\models" mkdir "dist\GateGuard\models"
  copy /y "models\face_detection_yunet_2023mar.onnx" "dist\GateGuard\models\" >nul
)
copy /y README.md "dist\GateGuard\" >nul
> "dist\GateGuard\run_demo.bat" echo @start "" "%%~dp0GateGuard.exe" --demo
copy /y "tools\update_app.bat" "dist\GateGuard\update.bat" >nul
copy /y "tools\update.ps1" "dist\GateGuard\update.ps1" >nul
set "GV="
for /f %%v in ('git rev-parse --short HEAD 2^>nul') do set "GV=%%v"
> "dist\GateGuard\VERSION.txt" echo %DATE% %TIME:~0,5% %GV%

call make_zip.bat nopause

echo.
echo ==========================================================
echo   Done:  dist\GateGuard\GateGuard.exe
echo          dist\GateGuard.zip  (copy this to the Victus, unzip, run GateGuard.exe)
echo   Demo:  GateGuard.exe --demo   or   run_demo.bat
echo ==========================================================
if /i not "%~1"=="nopause" pause
exit /b 0
