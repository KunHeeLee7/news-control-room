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
if "%~1"=="--pilot" (
  "%PY%" -u -m app.eval56 --base "%BASE%" --pilot
) else if "%~1"=="--compare" (
  "%PY%" -u -m app.eval56 --base "%BASE%" --compare
) else if "%~1"=="--check-compare" (
  "%PY%" -m app.eval56 --base "%BASE%" --check-compare
) else (
  "%PY%" -m app.eval56 --base "%BASE%"
)
exit /b %errorlevel%
