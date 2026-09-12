@echo off
chcp 65001 >nul
title Android 日志导出工具 - 打包

echo ============================================
echo  Android 日志导出工具 - Windows 一键打包
echo ============================================
echo.

REM 检查 Python
python --version >nul 2>&1
if %ERRORLEVEL% NEQ 0 (
    echo [错误] 未检测到 Python，请先安装 Python 3.6+
    echo 下载地址: https://www.python.org/downloads/
    pause
    exit /b 1
)
echo [OK] Python 已安装

REM 安装 PyInstaller
echo.
echo [1/2] 正在安装 PyInstaller...
python -m pip install pyinstaller -q
if %ERRORLEVEL% NEQ 0 (
    echo [错误] PyInstaller 安装失败
    pause
    exit /b 1
)
echo [OK] PyInstaller 安装完成

REM 打包
echo.
echo [2/2] 正在打包，请稍候...
python -m PyInstaller ^
    --onefile ^
    --windowed ^
    --name "RoadLogExporter" ^
    --noconfirm ^
    --clean ^
    main.py

if %ERRORLEVEL% NEQ 0 (
    echo.
    echo [错误] 打包失败
    pause
    exit /b 1
)

echo.
echo ============================================
echo  ✅ 打包成功！
echo.
echo  可执行文件:
echo  dist\RoadLogExporter.exe
echo.
echo  使用方法:
echo  1. 连接 Android 设备 (adb)
echo  2. 双击运行 RoadLogExporter.exe
echo  3. 选择日志类型和保存路径
echo  4. 点击"立即导出"或"开始定时"
echo.
echo  注意: 首次运行可能需要允许防火墙
echo ============================================
echo.
pause
