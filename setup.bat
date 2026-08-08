@echo off
REM 최초 1회: 가상환경 생성, 의존성 설치, .env 준비
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1

if not exist ".venv" (
  echo [BQ] 가상환경 생성
  python -m venv .venv
)

echo [BQ] 의존성 설치
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install -r requirements.txt

if not exist ".env" (
  copy .env.example .env
  echo [BQ] .env 를 만들었습니다. 접속정보와 LLM_MODEL 을 채우세요.
)

echo [BQ] 단위 테스트
.venv\Scripts\python.exe -m unittest discover -s tests
echo.
echo [BQ] 준비 완료. 다음: sql\ddl\bqx_tables.sql 실행 후 run_console.bat
endlocal
