@echo off
cd /d "%~dp0"
backend\.venv\Scripts\python.exe scripts\run_local.py xiaohongshu
if errorlevel 1 pause
