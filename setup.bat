@echo off
rem Prepares Python, packages and browser. Called by run.bat and update.bat.
rem Does nothing when everything is already installed.
setlocal
cd /d "%~dp0"
rem Install directly, not through the Windows proxy: pip cannot sign in to it.
rem To force a proxy for installs, set HTTPS_PROXY before running this.
if not defined HTTPS_PROXY set "NO_PROXY=*"
set "VPY=.venv\Scripts\python.exe"

if not exist "%VPY%" goto findpython
"%VPY%" -c "import sys" >nul 2>&1
if not errorlevel 1 goto packages
echo The Python environment is broken, rebuilding it...

:findpython
set "PY="
py -3 -c "import sys; sys.exit(sys.version_info < (3, 9))" >nul 2>&1
if not errorlevel 1 set "PY=py -3"
if defined PY goto makevenv
python -c "import sys; sys.exit(sys.version_info < (3, 9))" >nul 2>&1
if not errorlevel 1 set "PY=python"
if defined PY goto makevenv
echo.
echo Python 3.9 or newer was not found.
echo Install it from https://www.python.org/downloads/
echo Tick "Add python.exe to PATH" in the installer, then try again.
exit /b 1

:makevenv
echo First-time setup, this can take a few minutes...
%PY% -m venv --clear .venv
if errorlevel 1 goto failed

:packages
fc /b requirements.txt .venv\installed.txt >nul 2>&1
if not errorlevel 1 exit /b 0
echo Installing packages...
"%VPY%" -m pip install --disable-pip-version-check -q -r requirements.txt
if errorlevel 1 goto failed
echo Installing browser...
"%VPY%" -m playwright install --no-shell chromium
if errorlevel 1 goto failed
copy /y requirements.txt .venv\installed.txt >nul
echo Setup finished.
exit /b 0

:failed
echo.
echo Setup failed. Check the internet connection and the message above.
exit /b 1
