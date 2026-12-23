@echo off
setlocal EnableExtensions
title Restore Saathi
cd /d "%~dp0"

echo.
echo  Rebuilds the full Saathi setup in this folder:
echo    models\   the fine-tuned saathi model (from Hugging Face), the search model and the grader
echo    app\      packages installed and the interface built
echo    release\  Saathi-windows.zip, the installer package
echo  Needs Ollama (ollama.com), Node.js 22 or newer (nodejs.org), an internet connection,
echo  and about 25 GB of free space while it runs (about 15 GB when done).
echo.

set "OLLAMA=%LOCALAPPDATA%\Programs\Ollama\ollama.exe"
if not exist "%OLLAMA%" (
  echo  Ollama isn't installed. Install it from https://ollama.com, then run this again.
  pause
  exit /b 1
)
where node >nul 2>&1
if errorlevel 1 (
  echo  Node.js isn't installed. Install it from https://nodejs.org, then run this again.
  pause
  exit /b 1
)

rem A private Ollama server, on its own port, that keeps its models in this folder's models\.
rem Any other Ollama on this PC is left alone.
set "OLLAMA_MODELS=%~dp0models"
set "OLLAMA_HOST=127.0.0.1:11436"
set "OLLAMA_NO_CLOUD=1"
if not exist models mkdir models
start "Ollama (restore)" /min "%OLLAMA%" serve
timeout /t 5 /nobreak >nul

echo  [1/5] Downloading the fine-tuned model from Hugging Face (2.8 GB)...
if not exist "huggingface\saathi-Q4_K_M.gguf" (
  curl.exe -L --fail --retry 3 -o "huggingface\saathi-Q4_K_M.gguf" "https://huggingface.co/devarshh08/saathi-4b-gguf/resolve/main/saathi-Q4_K_M.gguf"
  if errorlevel 1 goto :fail
)

echo  [2/5] Adding it to Ollama as "saathi"...
"%OLLAMA%" create saathi -f huggingface\Modelfile
if errorlevel 1 goto :fail
rem Ollama keeps its own copy, so the download isn't needed any more.
del "huggingface\saathi-Q4_K_M.gguf"

echo  [3/5] Downloading the search model and the grader (about 8.5 GB)...
"%OLLAMA%" pull embeddinggemma
if errorlevel 1 goto :fail
"%OLLAMA%" pull gemma4:12b
if errorlevel 1 goto :fail

echo  [4/5] Installing the app's packages and building the interface...
pushd app
call npm install --no-audit --no-fund
if errorlevel 1 goto :failapp
call npm run build
if errorlevel 1 goto :failapp

echo  [5/5] Building the installer package (release\Saathi-windows.zip)...
node desktop\build.mjs --with-models --zip
if errorlevel 1 goto :failapp
popd

call :stop
echo.
echo  Done. Start Saathi with "Start AI Therapist.cmd" in this folder.
echo  The installer package for other PCs is release\Saathi-windows.zip. The release\Saathi
echo  folder next to it holds the same files unzipped; you can delete it to save 4.7 GB.
echo.
pause
exit /b 0

:failapp
popd
:fail
call :stop
echo.
echo  Something went wrong (see the messages above). Fix it and run this again:
echo  finished downloads aren't repeated.
echo.
pause
exit /b 1

:stop
powershell -NoProfile -Command "Get-NetTCPConnection -LocalPort 11436 -State Listen -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue }" >nul 2>&1
exit /b 0
