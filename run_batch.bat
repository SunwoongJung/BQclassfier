@echo off
REM Run a batch using the configuration saved by the console UI.
REM Settings live in data\run_settings.json - do not pass them here.
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
set LOG_FORMAT=text

if exist ".venv\Scripts\python.exe" (
  set "PY=.venv\Scripts\python.exe"
) else (
  set "PY=python"
)

echo [BQ] Saved run configuration:
"%PY%" main.py --show
if errorlevel 1 (
  echo [BQ] ERROR: could not read the run configuration
  exit /b 1
)

echo.
echo [BQ] Starting batch...
"%PY%" main.py %*
