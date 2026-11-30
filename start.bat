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

REM ── Free port 17613 if a previous bridge is still listening ──────────────
REM Use a temp file to avoid pipe escaping issues in for /f loops.
set "OLDPID="
netstat -aon > "%TEMP%\na_netstat.tmp" 2>nul
findstr ":17613" "%TEMP%\na_netstat.tmp" 2>nul | findstr "LISTENING" > "%TEMP%\na_port.tmp" 2>nul
for /f "tokens=5" %%a in (%TEMP%\na_port.tmp) do (
    set "OLDPID=%%a"
)
del "%TEMP%\na_netstat.tmp" 2>nul
del "%TEMP%\na_port.tmp" 2>nul
if defined OLDPID (
    echo   Replacing previous bridge (pid !OLDPID!) on port 17613...
    taskkill /F /T /PID !OLDPID! >nul 2>nul
    timeout /t 1 /nobreak >nul 2>nul
)

if exist "%~dp0bridge.exe" goto run_exe

REM ── Extension ID lock (optional but recommended) ──────────────────────────
REM Find your extension ID in chrome://extensions (Developer mode).
REM Set ONLY the ID string, NOT the chrome-extension:// prefix.
REM Example: set "ZS_BRIDGE_EXTENSION_IDS=abcdefghijklmnopabcdefghijklmnop"
REM Leave empty (or comment out) to allow any extension origin.
REM set "ZS_BRIDGE_EXTENSION_IDS="

REM ── Find Python 3 ─────────────────────────────────────────────────────────
REM Try: py launcher, python (excluding Windows Store stub), python3
set "PYCMD="
set "PYARGS="

REM Try py launcher first (installed with Python, avoids Store alias)
py -3 --version >nul 2>nul
if not errorlevel 1 (
    set "PYCMD=py"
    set "PYARGS=-3"
    goto found_python
)

REM Try python — but check it's real Python, not the Windows Store stub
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

REM Try python3
python3 --version >nul 2>nul
if not errorlevel 1 (
    set "PYCMD=python3"
    set "PYARGS="
    goto found_python
)

goto no_python

:found_python
echo   Using Python: !PYCMD! !PYARGS!

REM Check for bridge dependencies
!PYCMD! !PYARGS! -c "import websockets, aiohttp" >nul 2>nul
if errorlevel 1 (
    echo   Installing bridge dependencies (websockets, aiohttp)...
    !PYCMD! !PYARGS! -m pip install --user websockets aiohttp
    if errorlevel 1 (
        echo.
        echo   ERROR: Could not install dependencies.
        echo   Run manually: !PYCMD! !PYARGS! -m pip install websockets aiohttp
        echo.
        pause
        exit /b 1
    )
)

echo.
echo   NexusAgent bridge is running. Keep this window open.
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
echo   ERROR: Python 3 was not found on this system.
echo.
echo   The Windows Store stub was detected but it is not real Python.
echo   To fix this:
echo   1. Download Python 3.8+ from https://python.org
echo   2. During install, tick "Add Python to PATH"
echo   3. Disable the Store alias: Settings > Apps > Advanced app settings
echo      > App execution aliases > turn OFF "python.exe" and "python3.exe"
echo   4. Run start.bat again
echo.
echo   Or use the Python launcher (py) if you already have Python installed
echo   but it's not in PATH.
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
