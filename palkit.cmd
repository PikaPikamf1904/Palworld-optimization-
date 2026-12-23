@echo off
setlocal
rem The packaged runtime finds palkit by itself; an installed Python needs PYTHONPATH.
if exist "%~dp0runtime\python.exe" (
  "%~dp0runtime\python.exe" -m palkit %*
  exit /b
)
set "PYTHONPATH=%~dp0"
where py >nul 2>nul
if errorlevel 1 (python -m palkit %*) else (py -3 -m palkit %*)
