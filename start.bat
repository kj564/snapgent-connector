@echo off
setlocal enabledelayedexpansion
chcp 65001 >nul
title NexusAgent Bridge
cd /d "%~dp0"

if not exist "%~dp0logs" mkdir "%~dp0logs" >nul 2>nul

echo.
echo   Configuring MCP servers...
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup-config.ps1"
if errorlevel 1 (
    echo.
    echo   ERROR: Could not configure the MCP servers. Check the message above.
    echo.
    pause
    exit /b 1
)

REM Free the bridge port if a previous instance is still listening.
set "OLDPID="
for /f "tokens=5" %%a in ('netstat -aon ^| findstr ":17613 " ^| findstr LISTENING 2^>nul') do (
    set "OLDPID=%%a"
)
if defined OLDPID (
    echo   Replacing previous bridge ^(pid !OLDPID!^) on port 17613...
    taskkill /F /T /PID !OLDPID! >nul 2>nul
    timeout /t 1 /nobreak >nul
)

if exist "%~dp0bridge.exe" goto run_exe

REM ── Extension ID lock (optional but recommended) ──────────────────────────
REM Find your extension ID in chrome://extensions (Developer mode).
REM Set ONLY the ID string, NOT the chrome-extension:// prefix.
REM Example: set "ZS_BRIDGE_EXTENSION_IDS=abcdefghijklmnopabcdefghijklmnop"
REM Leave empty (or comment out) to allow any extension origin.
REM set "ZS_BRIDGE_EXTENSION_IDS="

where python >nul 2>nul
if errorlevel 1 goto no_python
python -c "import websockets, aiohttp" >nul 2>nul
if errorlevel 1 (
    echo   Installing bridge dependencies ^(websockets, aiohttp^)...
    python -m pip install --user websockets aiohttp
)

echo.
echo   NexusAgent bridge is running. Keep this window open.
echo.
python "%~dp0bridge.py"
set "BRIDGE_EXIT=%errorlevel%"
goto done

:run_exe
echo.
echo   NexusAgent bridge is running. Keep this window open.
echo.
"%~dp0bridge.exe"
set "BRIDGE_EXIT=%errorlevel%"
goto done

:no_python
echo.
echo   ERROR: neither bridge.exe nor Python 3 was found.
echo   Install Python 3.8+ from python.org ^(tick "Add to PATH"^), then run again.
echo.
pause
exit /b 1

:done
echo.
if not "%BRIDGE_EXIT%"=="0" (
    echo   Bridge stopped with ERROR code %BRIDGE_EXIT%.
) else (
    echo   Bridge stopped normally.
)
echo   Press any key to close.
pause >nul
exit /b 0
