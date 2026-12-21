@echo off
setlocal
cd /d "%~dp0"
call "%~dp0setup.bat"
if errorlevel 1 goto end

rem Tell the user when GitHub has a newer version. Skipped if git is missing.
set "RR_BEHIND=0"
if not exist ".git" goto menu
where git >nul 2>&1
if errorlevel 1 goto menu
set "GIT_TERMINAL_PROMPT=0"
git -c http.lowSpeedLimit=1 -c http.lowSpeedTime=10 fetch -q origin main >nul 2>&1
for /f %%n in ('git rev-list --count HEAD..origin/main 2^>nul') do set "RR_BEHIND=%%n"

:menu
".venv\Scripts\python.exe" rocketreach_scraper.py --menu
if errorlevel 11 goto end
if errorlevel 10 goto update
if errorlevel 1 goto end
exit /b 0

:update
rem Separate window: the update may replace this file while it is running.
start "" "%~dp0update.bat"
exit /b 0

:end
if not defined NOPAUSE pause
exit /b 1
