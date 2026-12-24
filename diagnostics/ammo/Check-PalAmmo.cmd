@echo off
set /p LABEL=Name for this PC, letters and digits only (example: brother): 
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0Check-PalAmmo.ps1" -Label "%LABEL%"
pause
