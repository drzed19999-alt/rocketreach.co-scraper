@echo off
rem Pulls the latest version from GitHub. Never touches your login or results.
setlocal
if "%~1"=="--go" goto go
rem Run from a temp copy, because the update may replace this very file.
rem mkdir fails if the name is taken, so two updates never share a copy.
:pick
set "TMPDIR=%TEMP%\rocketreach_update_%RANDOM%%RANDOM%"
mkdir "%TMPDIR%" 2>nul
if errorlevel 1 goto pick
set "TMPBAT=%TMPDIR%\update.bat"
copy /y "%~f0" "%TMPBAT%" >nul
"%TMPBAT%" --go "%~dp0."

:go
title RocketReach Scraper - Update
cd /d "%~2"
set "RC=1"
set "REPO=https://github.com/drzed19999-alt/rocketreach.co-scraper.git"

where git >nul 2>&1
if not errorlevel 1 goto havegit
echo Git was not found. Install it from https://git-scm.com/download/win
echo then run update.bat again.
goto end

:havegit
if exist ".git" goto fetch
echo Linking this folder to GitHub...
git init -q -b main
if errorlevel 1 goto end
git remote add origin "%REPO%"

:fetch
echo Checking GitHub...
git fetch -q origin main
if errorlevel 1 goto nofetch
rem A copied folder has no history yet: adopt GitHub's, leaving files alone.
git rev-parse -q --verify HEAD >nul 2>&1
if errorlevel 1 git reset -q origin/main

set "DIRTY="
for /f "delims=" %%a in ('git status --porcelain --untracked-files^=no') do set "DIRTY=1"
set "BEHIND=0"
for /f %%n in ('git rev-list --count HEAD..origin/main') do set "BEHIND=%%n"
if not defined DIRTY if "%BEHIND%"=="0" goto current
if not defined DIRTY goto merge

echo.
echo These program files differ from the GitHub version:
git status --short --untracked-files=no
echo.
choice /c YN /m "Set your changes aside (kept in git stash) and update"
if errorlevel 2 goto cancelled
if not errorlevel 1 goto cancelled
git -c user.name=local -c user.email=local@localhost stash push -q -m "Before update"
if errorlevel 1 goto end
echo Your changes are kept. To bring them back: git stash pop

:merge
if "%BEHIND%"=="0" goto deps
echo.
echo What's new:
git log --format="  - %%s" HEAD..origin/main
git merge -q --ff-only origin/main
if errorlevel 1 goto diverged
goto deps

:current
echo Already up to date.

:deps
call "%CD%\setup.bat"
if errorlevel 1 goto end
echo.
echo Done. Start the scraper with run.bat
set "RC=0"
goto end

:nofetch
echo Could not reach GitHub. Check the internet connection and try again.
goto end

:cancelled
echo Update cancelled, nothing was changed.
goto end

:diverged
echo This folder has its own commits, so it cannot update automatically.
echo Nothing was changed.

:end
echo.
if not defined NOPAUSE pause
(goto) 2>nul & del "%~f0" & rmdir "%~dp0." & exit /b %RC%
