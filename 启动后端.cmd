@echo off
cd /d "%~dp0"
backend\.venv\Scripts\python.exe scripts\run_local.py backend
if errorlevel 1 pause
