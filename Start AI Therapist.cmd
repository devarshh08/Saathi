@echo off
title Saathi
rem Double-click to start. Close this window to stop the app.

set "OLLAMA_MODELS=%~dp0models"
set "OLLAMA_NO_CLOUD=1"

rem Start Ollama if it isn't already running.
curl -s http://127.0.0.1:11434/api/version >nul 2>&1
if errorlevel 1 (
  echo Starting Ollama...
  start "Ollama" /min "%LOCALAPPDATA%\Programs\Ollama\ollama.exe" serve
  timeout /t 5 /nobreak >nul
)

cd /d "%~dp0"

rem First run only: a private Python environment (.venv) with the app's packages.
if exist ".venv\Scripts\python.exe" goto :web
set "PY="
py -3 -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>&1 && set "PY=py -3"
if not defined PY python -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>&1 && set "PY=python"
if not defined PY (
  echo Python 3.11 or newer isn't installed. Install it from https://www.python.org, then run this again.
  pause
  exit /b 1
)
echo Setting up Python packages, first run only...
%PY% -m venv .venv
if errorlevel 1 goto :fail
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto :fail

:web
rem First run only: build the interface (needs Node.js).
if exist "web\dist\index.html" goto :run
echo Building the interface, first run only...
pushd web
if not exist node_modules call npm install --no-audit --no-fund
call npm run build
popd
if not exist "web\dist\index.html" goto :fail

:run
".venv\Scripts\python.exe" -m saathi --open
exit /b 0

:fail
echo.
echo Something went wrong (see the messages above). Fix it and run this again.
pause
exit /b 1
