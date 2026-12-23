@echo off
setlocal
cd /d "%~dp0.."

set FOLIO_HOST=127.0.0.1
set FOLIO_PORT=8787
if "%FOLIO_SAFE_MODE%"=="" set FOLIO_SAFE_MODE=1

if not exist "dashboard\web\dist\index.html" (
  echo Building Folio web UI...
  pushd dashboard\web
  call npm install
  call npm run build
  popd
)

echo Starting Folio on http://%FOLIO_HOST%:%FOLIO_PORT%  (SAFE_MODE=%FOLIO_SAFE_MODE%)
if not exist "data" mkdir data
start "Folio API" /min cmd /c "python -m dashboard.api > data\folio-api.log 2>&1"
timeout /t 2 /nobreak >nul
start "" "http://%FOLIO_HOST%:%FOLIO_PORT%/"
echo Folio is launching. Closing the browser does not stop submissions.
echo To stop: scripts\stop-folio.bat
endlocal
