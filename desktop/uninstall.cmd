@echo off
setlocal EnableExtensions
title Uninstall Saathi
set "DEST=%LOCALAPPDATA%\Programs\Saathi"

echo.
echo  This removes the Saathi app and its shortcuts for %USERNAME%:
echo    %DEST%
echo.
echo  Your data folder (profile, sessions, notes, homework, mood) is NOT deleted.
echo.
choice /c YN /m " Uninstall Saathi"
if errorlevel 2 exit /b 0

rem Close Saathi and remove its shortcuts.
powershell -NoProfile -Command "$d = Join-Path $env:LOCALAPPDATA 'Programs\Saathi'; Get-Process pythonw,python,ollama,llama-server -ErrorAction SilentlyContinue | Where-Object { $_.Path -like ($d + '\*') } | Stop-Process -Force; foreach ($f in @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))) { Remove-Item -LiteralPath (Join-Path $f 'Saathi.lnk') -ErrorAction SilentlyContinue }" >nul 2>&1

rem Saathi's own settings, logs and window profile on this PC (not your data folder).
if exist "%LOCALAPPDATA%\Saathi" rmdir /s /q "%LOCALAPPDATA%\Saathi"

echo  Removing the app. This window will close.
cd /d "%TEMP%"
rem This file is inside the folder being removed, so the removal runs after it has closed.
start "" /min cmd /c timeout /t 3 /nobreak ^>nul ^& rmdir /s /q "%DEST%"
exit
