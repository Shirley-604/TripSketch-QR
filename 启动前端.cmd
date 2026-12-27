@echo off
cd /d "%~dp0"
backend\.venv\Scripts\python.exe scripts\run_local.py frontend
if errorlevel 1 pause
