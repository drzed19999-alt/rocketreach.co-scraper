@echo off
setlocal
title RocketReach Scraper
cd /d "%~dp0"
call "%~dp0setup.bat"
if errorlevel 1 goto end

rem Tell the user when GitHub has a newer version. Skipped if git is missing.
set "BEHIND=0"
if not exist ".git" goto menu
where git >nul 2>&1
if errorlevel 1 goto menu
set "GIT_TERMINAL_PROMPT=0"
git -c http.lowSpeedLimit=1 -c http.lowSpeedTime=10 fetch -q origin main >nul 2>&1
for /f %%n in ('git rev-list --count HEAD..origin/main 2^>nul') do set "BEHIND=%%n"

:menu
echo.
echo ========================================
echo   RocketReach Scraper
echo ========================================
if not "%BEHIND%"=="0" echo   * Update available: press 4 *
echo   1. Search
echo   2. Sign in to RocketReach
echo   3. Open results folder
echo   4. Update from GitHub
echo   5. Set proxy
echo   6. Exit
echo.
choice /c 123456 /n /m "Choose 1-6: "
if errorlevel 6 exit /b 0
if errorlevel 5 goto proxy
if errorlevel 4 goto update
if errorlevel 3 goto results
if errorlevel 2 goto login
if errorlevel 1 goto search
exit /b 1

:search
".venv\Scripts\python.exe" rocketreach_scraper.py
goto menu

:login
".venv\Scripts\python.exe" rocketreach_scraper.py --login
goto menu

:proxy
".venv\Scripts\python.exe" rocketreach_scraper.py --set-proxy
goto menu

:results
if not exist output mkdir output
start "" explorer "%~dp0output"
goto menu

:update
rem Separate window: the update may replace this file while it is running.
start "" "%~dp0update.bat"
exit /b 0

:end
if not defined NOPAUSE pause
exit /b 1
