@echo off
REM data\run_settings.json 에 저장된 설정으로 배치를 실행한다.
REM 설정은 콘솔의 [실험 실행] 탭에서 바꾼다. 여기에 옵션을 주지 않는다.
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
set LOG_FORMAT=text

if exist ".venv\Scripts\python.exe" (
  set PY=.venv\Scripts\python.exe
) else (
  set PY=python
)

echo [BQ] 실행 설정 확인
%PY% main.py --show
echo.
echo [BQ] 배치 시작
%PY% main.py %*
endlocal
