@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONDONTWRITEBYTECODE=1"
set "HF_HUB_OFFLINE=1"
set "ANONYMIZED_TELEMETRY=False"
set "BASE=%CD%"
if not exist "%BASE%\data\filings\rngd25.chroma\chroma.sqlite3" set "BASE=%CD%\..\..\news-control-room\backend"
set "PY=%CD%\.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=%BASE%\.venv\Scripts\python.exe"
if not exist "%PY%" exit /b 2
if "%~1"=="--run" goto build
"%PY%" -m app.live57 --base "%BASE%"
exit /b %errorlevel%

:build
set "VITE_API_URL=http://127.0.0.1:8013"
set "SITE=%CD%\data\live57-ui"
call npm.cmd run build --prefix ..\frontend -- --outDir "%SITE%" || exit /b 3
"%PY%" -u -m app.live57 --base "%BASE%" --run
exit /b %errorlevel%
