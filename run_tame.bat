@echo off
setlocal EnableExtensions
cd /d "%~dp0"

rem Tkinter UI for the Taming.io reindeer helper.
rem It uses its own small environment (.venv-tame) with pynput only.
set "VENV_DIR=.venv-tame"
set "VENV_PY=%VENV_DIR%\Scripts\python.exe"
set "REQ_FILE=requirements-tame.txt"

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

echo [run] Starting the Taming.io Reindeer Helper window...
"%VENV_PY%" "%~dp0tame_ui.py" %*
set "UI_EXIT=%ERRORLEVEL%"
if not "%UI_EXIT%"=="0" (
    echo.
    echo [error] tame_ui.py stopped with exit code %UI_EXIT%.
    pause
    endlocal & exit /b %UI_EXIT%
)
endlocal & exit /b 0

:fail
echo.
pause
endlocal & exit /b 1
