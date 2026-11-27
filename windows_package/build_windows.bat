@echo off
cd /d "%~dp0"
title LogExporter - Windows Build

echo ============================================
echo  LogExporter - Windows Build
echo ============================================
echo.

set "PY_CMD="
python --version >nul 2>&1
if %ERRORLEVEL% EQU 0 (
    set "PY_CMD=python"
    goto :found_py
)
py -3 --version >nul 2>&1
if %ERRORLEVEL% EQU 0 (
    set "PY_CMD=py -3"
    goto :found_py
)

echo [ERROR] Python 3.8+ not found. Please install Python and check "Add Python to PATH".
echo Download: https://www.python.org/downloads/
pause
exit /b 1

:found_py
echo [OK] Python detected: %PY_CMD%

echo.
echo [1/2] Installing pyinstaller and pywebview...
%PY_CMD% -m pip install --upgrade pyinstaller pywebview
if %ERRORLEVEL% NEQ 0 (
    echo [ERROR] Failed to install dependencies.
    pause
    exit /b 1
)
echo [OK] Dependencies installed.

echo.
echo [2/2] Building Windows desktop app...
if exist build rmdir /s /q build
if exist dist rmdir /s /q dist
if exist "LogExporter.spec" del /f /q "LogExporter.spec"

%PY_CMD% -m PyInstaller --onefile --windowed --name "LogExporter" --icon "assets\app-icon.ico" --add-data "preview.html;." --add-data "assets;assets" --noconfirm --clean desktop_app.py
if %ERRORLEVEL% NEQ 0 (
    echo [ERROR] Build failed.
    pause
    exit /b 1
)

%PY_CMD% -c "import os; os.replace('dist/LogExporter.exe', 'dist/\u65e5\u5fd7\u5bfc\u51fa\u5de5\u5177.exe')"

echo.
echo ============================================
echo  Build succeeded!
echo  Output: %~dp0dist\LogExporter -> dist\\*.exe
echo ============================================
echo.
pause
