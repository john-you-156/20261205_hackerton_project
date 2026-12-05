@echo off
rem ===== Victus: GateGuard folder - finds GateGuard.zip and updates this folder =====
cd /d "%~dp0"
title GateGuard - update
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0update.ps1"
if errorlevel 1 pause
