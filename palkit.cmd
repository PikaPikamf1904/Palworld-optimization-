@echo off
setlocal
set "PYTHONPATH=%~dp0"
where py >nul 2>nul
if errorlevel 1 (python -m palkit %*) else (py -3 -m palkit %*)
