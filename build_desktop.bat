@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion

echo.
echo ========================================
echo   Git Visual Manager - 桌面版打包工具
echo ========================================
echo.

cd /d "%~dp0"

:: 检查 Python 环境
python --version >nul 2>&1
if errorlevel 1 (
    echo [错误] 未找到 Python，请先安装 Python 3.10+
    pause
    exit /b 1
)

:: 检查 PyInstaller
python -c "import PyInstaller" >nul 2>&1
if errorlevel 1 (
    echo [信息] 正在安装 PyInstaller...
    pip install pyinstaller -q
)

:: 检查 PyWebView
python -c "import webview" >nul 2>&1
if errorlevel 1 (
    echo [信息] 正在安装 PyWebView...
    pip install pywebview -q
)

:: 安装项目依赖
echo [1/3] 正在安装项目依赖...
pip install -r requirements.txt -q
pip install pywebview -q
if errorlevel 1 (
    echo [错误] 依赖安装失败
    pause
    exit /b 1
)

:: 执行打包
echo [2/3] 正在打包桌面版（约需 3 分钟）...
python -m PyInstaller --onefile --windowed --name "Git仓库管理器" launcher_desktop.py ^
    --hidden-import webview ^
    --hidden-import webview.platforms ^
    --hidden-import webview.platforms.edgechromium ^
    --hidden-import webview.platforms.mshtml ^
    --hidden-import webview.platforms.winforms ^
    --hidden-import clr ^
    --hidden-import System ^
    --hidden-import System.Windows.Forms ^
    --hidden-import System.Drawing ^
    --hidden-import Microsoft.Web.WebView2 ^
    --hidden-import uvicorn ^
    --hidden-import uvicorn.logging ^
    --hidden-import uvicorn.loops ^
    --hidden-import uvicorn.loops.auto ^
    --hidden-import uvicorn.protocols ^
    --hidden-import uvicorn.protocols.http ^
    --hidden-import uvicorn.protocols.http.auto ^
    --hidden-import uvicorn.lifespan ^
    --hidden-import uvicorn.lifespan.on ^
    --hidden-import fastapi ^
    --hidden-import pydantic ^
    --hidden-import paramiko ^
    --hidden-import python_socks ^
    --hidden-import python_socks.sync ^
    --hidden-import dotenv ^
    --exclude PyQt5 --exclude PyQt6 --exclude PySide2 --exclude PySide6 ^
    --exclude tkinter --exclude matplotlib --exclude PIL ^
    --exclude numpy --exclude pandas --exclude jupyter --exclude IPython ^
    --clean --noconfirm 2>nul

:: 检查结果
if exist "dist\Git仓库管理器.exe" (
    echo [3/3] 桌面版打包成功！
    echo.
    echo 输出文件:
    dir /b dist\Git仓库管理器.exe
    echo.
    echo 使用方式:
    echo   双击运行 Git仓库管理器.exe
    echo   直接弹出桌面窗口，无需浏览器
) else (
    echo [错误] 打包失败，请检查错误信息
    pause
    exit /b 1
)

echo.
pause
