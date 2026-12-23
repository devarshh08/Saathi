@echo off
setlocal EnableExtensions
title Install Saathi
set "SRC=%~dp0"
set "DEST=%LOCALAPPDATA%\Programs\Saathi"

echo.
echo  Installing Saathi for %USERNAME% only.
echo  It goes into your own Windows user folder, which other users of this PC can't open:
echo    %DEST%
echo.

if /i "%SRC%"=="%DEST%\" (
  echo  Saathi is already installed here. Open it with the Saathi shortcut.
  echo.
  pause
  exit /b 0
)

rem Close a running copy first, or its files can't be replaced.
powershell -NoProfile -Command "$d = Join-Path $env:LOCALAPPDATA 'Programs\Saathi'; Get-Process pythonw,python,ollama,llama-server -ErrorAction SilentlyContinue | Where-Object { $_.Path -like ($d + '\*') } | Stop-Process -Force" >nul 2>&1

rem Replace the app files from an earlier version (your data folder is never in here).
for %%F in (app runtime web knowledge models) do if exist "%DEST%\%%F" rmdir /s /q "%DEST%\%%F"

echo  Copying files (about 5 GB, this takes a minute or two)...
robocopy "%SRC%." "%DEST%" /E /XF "Install Saathi.cmd" /NFL /NDL /NJH /NJS /NP /R:2 /W:2 >nul
if errorlevel 8 (
  echo.
  echo  Copying failed. Close Saathi if it is open, then run this again.
  echo.
  pause
  exit /b 1
)

rem Make Saathi create fresh shortcuts that point to the installed copy.
del "%LOCALAPPDATA%\Saathi\shortcuts-created" >nul 2>&1

echo  Starting Saathi...
rem Give Saathi its own (empty) input and output, so it doesn't hold this window's console open.
start "" "%DEST%\runtime\python\pythonw.exe" -m saathi.launcher <nul >nul 2>nul

echo.
echo  Done. Saathi is installed. From now on, open it with the Saathi shortcut
echo  on your Desktop or in the Start menu.
echo.
echo  You can now delete the folder you unzipped, and the zip file.
echo.
pause
