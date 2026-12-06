@echo off
rem ===== L540: stop the automatic build =====
schtasks /delete /tn GateGuardAutoBuild /f
pause
