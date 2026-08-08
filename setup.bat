@echo off
REM First-time setup: virtualenv, dependencies, .env, unit tests.
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1

where python >nul 2>nul
if errorlevel 1 (
  echo [BQ] ERROR: python not found on PATH.
  echo [BQ] Install Python 3.11+ and tick "Add python.exe to PATH".
  exit /b 1
)

if not exist ".venv" (
  echo [BQ] Creating virtualenv...
  python -m venv .venv
  if errorlevel 1 (
    echo [BQ] ERROR: failed to create .venv
    exit /b 1
  )
)

echo [BQ] Installing dependencies...
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install -r requirements.txt
if errorlevel 1 (
  echo [BQ] ERROR: dependency install failed
  exit /b 1
)

if not exist ".env" (
  copy .env.example .env >nul
  echo [BQ] Created .env - fill in ORACLE_*, OPENAI_*, LLM_MODEL
)

echo [BQ] Running unit tests...
.venv\Scripts\python.exe -m unittest discover -s tests
if errorlevel 1 (
  echo [BQ] ERROR: tests failed
  exit /b 1
)

echo.
echo [BQ] Ready. Next: run sql\ddl\bqx_tables.sql, then run_console.bat
