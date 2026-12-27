@echo off
cd /d "%~dp0"
set PYTHONUTF8=1
py -3.13 -V >nul 2>&1
if errorlevel 1 goto py312
py -3.13 scripts\setup_local.py
goto done
:py312
py -3.12 scripts\setup_local.py
:done
pause
