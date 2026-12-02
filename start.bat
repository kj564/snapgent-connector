@echo off
setlocal enabledelayedexpansion
chcp 65001 >nul 2>nul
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
for /f "tokens=5" %%a in ('netstat -aon ^| findstr :17613 ^| findstr LISTENING 2^>nul') do (
    set "OLDPID=%%a"
)
if defined OLDPID (
    echo   Replacing previous bridge ^(pid !OLDPID!^) on port 17613...
    taskkill /F /T /PID !OLDPID! >nul 2>nul
    timeout /t 1 /nobreak >nul 2>nul
)

REM ── Extension ID lock (optional but recommended) ──────────────────────────
REM Find your extension ID in chrome://extensions (Developer mode).
REM Set ONLY the ID string, NOT the chrome-extension:// prefix.
REM Example: set "ZS_BRIDGE_EXTENSION_IDS=abcdefghijklmnopabcdefghijklmnop"
REM Leave empty (or comment out) to allow any extension origin.
REM set "ZS_BRIDGE_EXTENSION_IDS="

REM ── Run the bridge ────────────────────────────────────────────────────────
REM Prefer bridge.exe (no Python needed, works out of the box).
REM Fall back to python bridge.py (has security patches: host guard, CORS,
REM add_server disabled, extension ID lock). Delete bridge.exe to force Python.
if exist "%~dp0bridge.exe" goto run_exe

REM ── Python fallback (security-patched bridge.py) ──────────────────────────
REM Try py launcher first, then python (excluding Windows Store stub), then python3
set "PYCMD="
set "PYARGS="

py -3 --version >nul 2>nul
if not errorlevel 1 (
    set "PYCMD=py"
    set "PYARGS=-3"
    goto found_python
)

for /f "delims=" %%i in ('where python 2^>nul') do (
    echo %%i | findstr /i "WindowsApps" >nul 2>nul
    if errorlevel 1 (
        "%%i" --version >nul 2>nul
        if not errorlevel 1 (
            set "PYCMD=%%i"
            set "PYARGS="
            goto found_python
        )
    )
)

python3 --version >nul 2>nul
if not errorlevel 1 (
    set "PYCMD=python3"
    set "PYARGS="
    goto found_python
)

goto no_python

:found_python
echo   Using Python: !PYCMD! !PYARGS!
!PYCMD! !PYARGS! -c "import websockets, aiohttp" >nul 2>nul
if errorlevel 1 (
    echo   Installing bridge dependencies (websockets, aiohttp)...
    !PYCMD! !PYARGS! -m pip install --user websockets aiohttp
)

echo.
echo   NexusAgent bridge is running (Python mode - security patches active).
echo   Keep this window open.
echo.
!PYCMD! !PYARGS! "%~dp0bridge.py"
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
echo   ERROR: bridge.exe not found and Python 3 was not found.
echo.
echo   To fix:
echo   1. Re-download the release (bridge.exe is included)
echo   OR
echo   2. Install Python 3.8+ from python.org (tick "Add to PATH")
echo      Disable Store alias: Settings > Apps > Advanced app settings
echo      > App execution aliases > turn OFF python.exe and python3.exe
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
