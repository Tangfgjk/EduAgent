@echo off
setlocal
cd /d "%~dp0.."
if not exist ".venv\Scripts\python.exe" (
  echo Wenjin requires the project Python environment in .venv.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -I "integrations\run_mcp.py" --workspace --browser --allow-checks
if errorlevel 1 pause
