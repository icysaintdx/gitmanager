@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion

title Git Visual Manager

echo.
echo  ========================================
echo    Git Visual Manager - 仓库可视化管理
echo  ========================================
echo.

cd /d "%~dp0"

:: 设置端口（可修改）
set PORT=8900

:: 获取本机 IP
for /f "tokens=2 delims=:" %%a in ('ipconfig ^| findstr /i "IPv4" ^| findstr /v "127.0.0.1"') do (
    set "LOCAL_IP=%%a"
    set "LOCAL_IP=!LOCAL_IP: =!"
    goto :found_ip
)
:found_ip

echo  正在启动服务，请稍候...
echo.
echo  访问地址:
echo    本地: http://localhost:%PORT%
if defined LOCAL_IP (
echo    局域网: http://!LOCAL_IP!:%PORT%
)
echo.
echo  按 Ctrl+C 停止服务
echo  ========================================
echo.

:: 延迟打开浏览器
start "" cmd /c "timeout /t 3 /nobreak >nul && start http://localhost:%PORT%"

:: 启动服务
git-visual-manager.exe --port %PORT%

echo.
echo  服务已停止
pause
