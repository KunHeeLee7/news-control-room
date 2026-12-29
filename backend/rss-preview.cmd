@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "VITE_NCR_RSS=1"
set "VITE_API_URL=/"
pushd "..\frontend" || exit /b 1
if not exist "node_modules\.bin\vite.cmd" (
  call npm.cmd ci --no-audit --no-fund || exit /b 1
)
call npm.cmd run build -- --outDir "../backend/data/rss-preview/site" || exit /b 1
popd
echo Local RSS preview only. No API key needed. Press Ctrl+C to stop.
uv run --frozen python -m uvicorn app.rss_service:preview --factory --host 127.0.0.1 --port 8339
exit /b %errorlevel%
