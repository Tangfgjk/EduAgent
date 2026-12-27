@echo off
setlocal
cd /d "%~dp0.."
".venv\Scripts\python.exe" -I -X utf8 "integrations\local_qwen.py" --choose --browser
if errorlevel 1 pause
