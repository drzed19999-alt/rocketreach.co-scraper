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
title OUTLAWS - RocketReach Update
cd /d "%~2"
rem Colour codes. The for line is the usual way to get an ESC character.
if not defined ESC for /f %%a in ('echo prompt $E^| cmd /d') do set "ESC=%%a"
set "RED=%ESC%[91m"
set "GREEN=%ESC%[92m"
set "YELLOW=%ESC%[93m"
set "GOLD=%ESC%[38;2;242;183;5m"
set "BOLD=%ESC%[1;97m"
set "DIM=%ESC%[2m"
set "OFF=%ESC%[0m"
rem ESC(0 switches to line-drawing characters, where q is a horizontal line.
set "RULE=%GOLD%%ESC%(0qqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqq%ESC%(B%OFF%"
cls
echo %RULE%
echo   %GOLD%$%OFF%  %BOLD%OUTLAWS%OFF%   %DIM%- RocketReach%OFF%
echo   %DIM%update from GitHub%OFF%
echo %RULE%
echo.
set "RC=1"
set "REPO=https://github.com/drzed19999-alt/rocketreach.co-scraper.git"

where git >nul 2>&1
if not errorlevel 1 goto havegit
echo %RED%Git was not found.%OFF% Install it from https://git-scm.com/download/win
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
echo %YELLOW%These program files differ from the GitHub version:%OFF%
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
echo %BOLD%What's new:%OFF%
git log --format="  - %%s" HEAD..origin/main
git merge -q --ff-only origin/main
if errorlevel 1 goto diverged
goto deps

:current
echo %GREEN%Already up to date.%OFF%

:deps
call "%CD%\setup.bat"
if errorlevel 1 goto end
echo.
echo %GREEN%Done.%OFF% Start the scraper with run.bat
set "RC=0"
goto end

:nofetch
echo %RED%Could not reach GitHub.%OFF% Check the internet connection and try again.
goto end

:cancelled
echo %YELLOW%Update cancelled, nothing was changed.%OFF%
goto end

:diverged
echo %RED%This folder has its own commits, so it cannot update automatically.%OFF%
echo Nothing was changed.

:end
echo.
if not defined NOPAUSE pause
(goto) 2>nul & del "%~f0" & rmdir "%~dp0." & exit /b %RC%
