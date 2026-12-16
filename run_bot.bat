@echo off
setlocal EnableExtensions
cd /d "%~dp0"

rem Normal runs use .venv and requirements.txt.
rem Debug runs (run_bot.bat --debug) use .venv-debug, because a visible
rem OpenCV window needs the GUI build instead of opencv-python-headless.
set "VENV_DIR=.venv"
set "REQ_FILE=requirements.txt"
set "IS_DEBUG=0"

for %%A in (%*) do if /I "%%~A"=="--debug" set "IS_DEBUG=1"
if "%IS_DEBUG%"=="1" (
    set "VENV_DIR=.venv-debug"
    set "REQ_FILE=requirements-debug.txt"
)

set "VENV_PY=%VENV_DIR%\Scripts\python.exe"

if not exist "%VENV_PY%" (
    echo [setup] Creating local Python environment in %VENV_DIR% ...
    where py >nul 2>nul
    if not errorlevel 1 py -3 -m venv "%VENV_DIR%"
    if not exist "%VENV_PY%" (
        where python >nul 2>nul
        if not errorlevel 1 python -m venv "%VENV_DIR%"
    )
    if not exist "%VENV_PY%" (
        echo [error] Python 3 was not found, or the environment could not be created.
        echo Install Python 3.9 or newer from https://www.python.org/downloads/
        echo and enable "Add python.exe to PATH", then run this file again.
        goto :fail
    )
)

echo [setup] Checking dependencies in %VENV_DIR% ...
"%VENV_PY%" -m pip install --quiet --disable-pip-version-check --no-input -r "%REQ_FILE%"
if errorlevel 1 (
    echo [error] Could not install dependencies. Check your internet connection and try again.
    goto :fail
)

echo [run] Starting the Taming.io reindeer helper. Press F8 to stop.
echo [run] Keep the Taming.io browser window focused when the countdown ends.
"%VENV_PY%" "%~dp0bot.py" %*
set "BOT_EXIT=%ERRORLEVEL%"
if not "%BOT_EXIT%"=="0" (
    echo.
    echo [error] bot.py stopped with exit code %BOT_EXIT%.
    pause
    endlocal & exit /b %BOT_EXIT%
)
endlocal & exit /b 0

:fail
echo.
pause
endlocal & exit /b 1
