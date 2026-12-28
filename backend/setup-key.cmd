@echo off
setlocal
cd /d "%~dp0" || exit /b 2
set "PYTHONUTF8=1"
".venv\Scripts\python.exe" -B -m app.project_key
set "RC=%errorlevel%"
pause
exit /b %RC%
