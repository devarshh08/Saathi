@echo off
title Updating knowledge base
rem Run this after adding PDFs, EPUBs or text files to knowledge\books or knowledge\manuals,
rem or after editing the exercise cards in knowledge\cards. Then restart the app.

set "OLLAMA_MODELS=%~dp0models"
set "OLLAMA_NO_CLOUD=1"
curl -s http://127.0.0.1:11434/api/version >nul 2>&1
if errorlevel 1 (
  echo Starting Ollama...
  start "Ollama" /min "%LOCALAPPDATA%\Programs\Ollama\ollama.exe" serve
  timeout /t 10 /nobreak >nul
)

cd /d "%~dp0app"
call npm run kb
echo.
pause
