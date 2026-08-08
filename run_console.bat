@echo off
REM Start the experiment console at http://localhost:8000
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
set LOG_FORMAT=text

if exist ".venv\Scripts\python.exe" (
  set "PY=.venv\Scripts\python.exe"
) else (
  set "PY=python"
)

echo [BQ] Console starting - http://localhost:8000
"%PY%" -m uvicorn webapp.server:app --port 8000 %*
