@echo off
setlocal
cd /d "%~dp0" || exit /b 2
set "PYTHONUTF8=1"
set "PYTHONDONTWRITEBYTECODE=1"
set "HF_HUB_OFFLINE=1"
set "ANONYMIZED_TELEMETRY=False"
set "PY=%CD%\.venv\Scripts\python.exe"
if not exist "%PY%" (
  echo Missing backend virtual environment. Install the project first.
  exit /b 2
)
if /i "%~1"=="--auto" goto automatic
if /i "%~1"=="--check" goto offline
if not "%~1"=="" exit /b 2
echo 6.5-A.1 - Checking local data and stored configuration.
"%PY%" -B -u -m app.quality_trial --live
set "RC=%errorlevel%"
echo Trial exit code %RC%. No automatic retry.
exit /b %RC%

:automatic
"%PY%" -B -u -m app.quality_trial --auto
exit /b %errorlevel%

:offline
"%PY%" -B -u -m app.quality_trial --check
exit /b %errorlevel%
