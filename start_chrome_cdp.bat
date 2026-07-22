@echo off
echo ========================================
echo   WebNovelCrawler - Starting
echo ========================================
echo.

REM Start backend server in background. -u keeps log lines visible immediately.
start "WebNovelCrawler Server" /min python -u server.py
echo [OK] Backend server started on http://localhost:5000
echo.

REM Use a dedicated profile so the user's normal Chrome windows stay untouched.
set "CDP_PORT=9222"
set "CDP_PROFILE=%LOCALAPPDATA%\WebNovelCrawler\chrome-cdp-profile"
set "CHROME_EXE=%ProgramFiles%\Google\Chrome\Application\chrome.exe"

if not exist "%CHROME_EXE%" set "CHROME_EXE=%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"
if not exist "%CHROME_EXE%" (
    echo [ERROR] Google Chrome was not found. Update CHROME_EXE in this script.
    pause
    exit /b 1
)

if not exist "%CDP_PROFILE%" mkdir "%CDP_PROFILE%"

REM If this endpoint is already running, reuse it instead of starting or closing Chrome.
curl.exe --silent --fail http://127.0.0.1:%CDP_PORT%/json/version >nul 2>&1
if not errorlevel 1 goto cdp_ready

REM Do not kill or reuse the user's normal Chrome profile.
echo Starting separate WebNovelCrawler CDP Chrome window (port %CDP_PORT%)...
start "WebNovelCrawler CDP Chrome" "%CHROME_EXE%" --remote-debugging-address=127.0.0.1 --remote-debugging-port=%CDP_PORT% --user-data-dir="%CDP_PROFILE%" --new-window "%~dp0cdp_browser_home.html"
timeout /t 3 /nobreak >nul

curl.exe --silent --fail http://127.0.0.1:%CDP_PORT%/json/version >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Chrome CDP failed to start on port %CDP_PORT%!
    pause
    exit /b 1
)

:cdp_ready
echo [OK] Chrome CDP is running on port %CDP_PORT%.
echo [INFO] Your normal Chrome windows were not closed.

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
