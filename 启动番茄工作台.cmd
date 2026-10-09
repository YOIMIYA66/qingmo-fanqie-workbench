@echo off
if not exist "%~dp0.venv\Scripts\python.exe" (
  echo Run scripts/setup-fanqie.ps1 first to install dependencies.
  pause
  exit /b 1
)
"%~dp0.venv\Scripts\python.exe" "%~dp0scripts\run_fanqie.py" %*
pause
