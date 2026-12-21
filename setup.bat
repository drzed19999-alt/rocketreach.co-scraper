@echo off
rem Prepares Python, packages and browser. Called by run.bat and update.bat.
rem Does nothing when everything is already installed.
setlocal
rem Colour codes. The for line is the usual way to get an ESC character.
if not defined ESC for /f %%a in ('echo prompt $E^| cmd /d') do set "ESC=%%a"
set "RED=%ESC%[91m"
set "GREEN=%ESC%[92m"
set "YELLOW=%ESC%[93m"
set "GOLD=%ESC%[38;2;242;183;5m"
set "BOLD=%ESC%[1;97m"
set "DIM=%ESC%[2m"
set "OFF=%ESC%[0m"
cd /d "%~dp0"
rem Install directly, not through the Windows proxy: pip cannot sign in to it.
rem To force a proxy for installs, set HTTPS_PROXY before running this.
if not defined HTTPS_PROXY set "NO_PROXY=*"
set "VPY=.venv\Scripts\python.exe"

if not exist "%VPY%" goto findpython
"%VPY%" -c "import sys" >nul 2>&1
if not errorlevel 1 goto packages
echo %YELLOW%The Python environment is broken, rebuilding it...%OFF%

:findpython
set "PY="
py -3 -c "import sys; sys.exit(sys.version_info < (3, 9))" >nul 2>&1
if not errorlevel 1 set "PY=py -3"
if defined PY goto makevenv
python -c "import sys; sys.exit(sys.version_info < (3, 9))" >nul 2>&1
if not errorlevel 1 set "PY=python"
if defined PY goto makevenv
echo.
echo %RED%Python 3.9 or newer was not found.%OFF%
echo Install it from https://www.python.org/downloads/
echo Tick "Add python.exe to PATH" in the installer, then try again.
exit /b 1

:makevenv
echo %GOLD%First-time setup, this can take a few minutes...%OFF%
%PY% -m venv --clear .venv
if errorlevel 1 goto failed

:packages
fc /b requirements.txt .venv\installed.txt >nul 2>&1
if not errorlevel 1 exit /b 0
echo %GOLD%Installing packages...%OFF%
"%VPY%" -m pip install --disable-pip-version-check -q -r requirements.txt
if errorlevel 1 goto failed
echo %GOLD%Installing browser...%OFF%
"%VPY%" -m playwright install --no-shell chromium
if errorlevel 1 goto failed
copy /y requirements.txt .venv\installed.txt >nul
echo %GREEN%Setup finished.%OFF%
exit /b 0

:failed
echo.
echo %RED%Setup failed. Check the internet connection and the message above.%OFF%
exit /b 1
