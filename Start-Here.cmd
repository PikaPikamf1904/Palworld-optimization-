@echo off
title Palworld optimization kit
if not exist "%~dp0palkit\__main__.py" (
  echo Extract the whole .zip first, then start this file from the extracted folder.
  pause
  exit /b 1
)
call "%~dp0palkit.cmd" %*
pause
