@echo off
setlocal
echo Stopping Folio listeners on port 8787...
for /f "tokens=5" %%P in ('netstat -ano ^| findstr ":8787" ^| findstr "LISTENING"') do (
  taskkill /PID %%P /F >nul 2>&1
)
echo Done. Background jobs already running in publisher tools are not cancelled by this script.
endlocal
