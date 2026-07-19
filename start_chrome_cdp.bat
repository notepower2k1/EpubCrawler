@echo off
echo ========================================
echo   WebToEpub - Starting
echo ========================================
echo.

REM Start backend server in background
start "WebToEpub Server" /min python server.py
echo [OK] Backend server started on http://localhost:5000
echo.

REM Kill all Chrome processes
echo Closing all Chrome windows...
taskkill /F /IM chrome.exe >nul 2>&1
timeout /t 2 /nobreak >nul
echo [OK] Chrome closed.
echo.

REM Create temp directory for Chrome debug profile
if not exist "C:\temp\chrome-debug" mkdir "C:\temp\chrome-debug"

REM Start Chrome with CDP
echo Starting Chrome with CDP (port 9222)...
start "" "C:\Program Files\Google\Chrome\Application\chrome.exe" --remote-debugging-port=9222 --user-data-dir=C:\temp\chrome-debug
timeout /t 3 /nobreak >nul

REM Verify CDP is running
netstat -ano | findstr :9222 >nul
if %errorlevel%==0 (
    echo [OK] Chrome CDP is running on port 9222
) else (
    echo [ERROR] Chrome CDP failed to start!
    pause
    exit /b 1
)

echo.
echo ========================================
echo   Ready!
echo ========================================
echo.
echo 1. Open target website in Chrome (solve Cloudflare if needed)
echo 2. In extension, enter CDP URL: http://127.0.0.1:9222
echo 3. Click Start Crawl
echo.
echo Press any key to close this window...
pause >nul
