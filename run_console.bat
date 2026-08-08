@echo off
REM 실험 콘솔을 띄운다. http://localhost:8000
REM PYTHONUTF8 이 없으면 Windows 콘솔에서 한글 로그가 깨진다.
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
set LOG_FORMAT=text

if exist ".venv\Scripts\python.exe" (
  set PY=.venv\Scripts\python.exe
) else (
  set PY=python
)

echo [BQ] 실험 콘솔 시작 - http://localhost:8000
%PY% -m uvicorn webapp.server:app --port 8000 %*
endlocal
