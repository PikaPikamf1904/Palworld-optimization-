@echo off
title Palworld optimization kit
if not exist "%~dp0palkit\__main__.py" (
  echo Extract the whole .zip first, then start this file from the extracted folder.
  pause
  exit /b 1
)
call "%~dp0palkit.cmd" %*
if errorlevel 1 goto hold
rem The menu was closed on purpose. After any other command, leave the output readable.
if "%~1"=="" exit /b 0
if "%~1"=="menu" exit /b 0
:hold
pause
