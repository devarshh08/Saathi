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

cd /d "%~dp0app"
if not exist node_modules (
  echo Installing packages, first run only...
  call npm install
)
call npm start
