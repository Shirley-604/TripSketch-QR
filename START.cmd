@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PORTABLE_NODE=%~dp0.local\node-v22.24.0-win-x64"
if exist "%PORTABLE_NODE%\node.exe" set "PATH=%PORTABLE_NODE%;%PATH%"
set "npm_config_cache=%~dp0.local\npm-cache"
where node >nul 2>&1 || goto requirements
where npm.cmd >nul 2>&1 || goto requirements
if not exist backend\.venv\Scripts\python.exe goto setup
if not exist frontend\node_modules\vite\bin\vite.js goto setup
if exist .local\ready goto launch
:setup
py -3 -c "import sys;assert sys.version_info >= (3,12)" >nul 2>&1
if errorlevel 1 goto fallback
py -3 scripts\setup_local.py
if errorlevel 1 goto failed
goto ready
:fallback
python -c "import sys;assert sys.version_info >= (3,12)" || goto requirements
python scripts\setup_local.py
if errorlevel 1 goto failed
:ready
if not exist .local mkdir .local
echo OK>.local\ready
:launch
set "PATH=%~dp0backend\.venv\Scripts;%PATH%"
backend\.venv\Scripts\python.exe scripts\start_project.py
if errorlevel 1 goto failed
backend\.venv\Scripts\python.exe scripts\open_trip.py
if errorlevel 1 goto failed
exit /b 0
:requirements
echo Python 3.12 or newer and a local Node.js runtime with npm are required.
:failed
echo Check the errors above and .local\logs
pause
exit /b 1
