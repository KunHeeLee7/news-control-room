@echo off
setlocal
cd /d "%~dp0"
set "PYTHONPATH=%CD%"
set "PYTHONDONTWRITEBYTECODE=1"
set "PYTHONUTF8=1"
set "ANONYMIZED_TELEMETRY=False"
set "HF_HUB_OFFLINE=1"
set "BASE=%CD%"
if not exist "%BASE%\.venv\Scripts\python.exe" set "BASE=%CD%\..\..\news-control-room\backend"
if not exist "%BASE%\.venv\Scripts\python.exe" (
  echo No backend environment. Run uv sync --frozen in backend first.
  exit /b 1
)
set "FILINGS=%CD%\data\filings"
if not exist "%FILINGS%\nvda.sqlite3.filings" set "FILINGS=%CD%\..\..\news-control-room\backend\data\filings"
set "OUT=%~1"
if not defined OUT set "OUT=%TEMP%\ncr57d-%RANDOM%-%RANDOM%"
if not exist "%OUT%\site\index.html" (
  if exist "%OUT%" exit /b 2
  mkdir "%OUT%" || exit /b 2
  call :build || exit /b 3
)
echo Test folder: %OUT%
"%BASE%\.venv\Scripts\python.exe" -u tests\browser57.py "%OUT%" --filings "%FILINGS%"
exit /b %errorlevel%

:build
set "VITE_API_URL=http://127.0.0.1:8011"
call npm.cmd run build --prefix ..\frontend -- --outDir "%OUT%\site" || exit /b 3
set "VITE_API_URL=http://127.0.0.1:8012"
call npm.cmd run build --prefix ..\frontend -- --outDir "%OUT%\site\nvda" --base=/nvda/ || exit /b 3
set "VITE_API_URL="
call npm.cmd run build --prefix ..\frontend -- --outDir "%OUT%\site\demo" --base=/demo/ || exit /b 3
exit /b 0
