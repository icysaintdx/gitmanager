@echo off
chcp 65001 >nul
setlocal

title Git Visual Manager - 仓库可视化管理工具

echo.
echo  ╔══════════════════════════════════════════╗
echo  ║    Git Visual Manager - 仓库可视化管理    ║
echo  ╚══════════════════════════════════════════╝
echo.

cd /d "%~dp0"

:: 检查 Python 环境
python --version >nul 2>&1
if errorlevel 1 (
    echo [错误] 未找到 Python
    echo 请先安装 Python 3.10 或更高版本
    echo 下载地址: https://www.python.org/downloads/
    pause
    exit /b 1
)

:: 检查并安装依赖
python -c "import fastapi" >nul 2>&1
if errorlevel 1 (
    echo [首次运行] 正在安装必要依赖...
    pip install fastapi uvicorn pydantic paramiko python-dotenv -q
    echo [完成] 依赖安装完成
    echo.
)

:: 获取本机 IP 地址
for /f "tokens=2 delims=:" %%a in ('ipconfig ^| findstr /i "IPv4" ^| findstr /v "127.0.0.1"') do (
    set "LOCAL_IP=%%a"
    set "LOCAL_IP=!LOCAL_IP: =!"
    goto :found_ip
)
:found_ip

:: 启动服务
echo  正在启动服务...
echo.
echo  ┌─────────────────────────────────────────┐
echo  │  访问地址:                               │
echo  │    本地: http://localhost:8900            │
if defined LOCAL_IP (
echo  │    局域网: http://!LOCAL_IP!:8900        │
)
echo  │                                         │
echo  │  按 Ctrl+C 停止服务                      │
echo  └─────────────────────────────────────────┘
echo.

:: 尝试打开浏览器
start "" "http://localhost:8900" 2>nul

:: 启动 Python 服务
python -m git_visual --port 8900

echo.
echo 服务已停止
pause
