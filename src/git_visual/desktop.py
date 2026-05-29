"""Git Visual Manager 桌面应用入口

使用 PyWebView 将 Web UI 嵌入桌面窗口，无需浏览器
"""

import sys
import threading
import time
import socket
import webview


def find_free_port(start: int = 8900, end: int = 9000) -> int:
    """查找可用端口"""
    for port in range(start, end):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind(('127.0.0.1', port))
                return port
        except OSError:
            continue
    raise RuntimeError("无法找到可用端口")


def run_server(host: str, port: int, ready_event: threading.Event):
    """后台启动 Web 服务器"""
    import uvicorn
    from .web.app import create_app

    app = create_app()
    ready_event.set()
    uvicorn.run(app, host=host, port=port, log_level="warning")


def main():
    """桌面应用主入口"""
    # 查找可用端口
    port = find_free_port()
    host = "127.0.0.1"

    # 启动事件
    ready_event = threading.Event()

    # 后台启动 Web 服务器
    server_thread = threading.Thread(
        target=run_server,
        args=(host, port, ready_event),
        daemon=True
    )
    server_thread.start()

    # 等待服务器就绪
    ready_event.wait(timeout=10)
    time.sleep(1.5)  # 额外等待 uvicorn 完全启动

    # 创建桌面窗口
    window = webview.create_window(
        title="Git Visual Manager - 仓库可视化管理",
        url=f"http://{host}:{port}",
        width=1400,
        height=900,
        min_size=(1000, 600),
        resizable=True,
        text_select=True,
    )

    # 启动窗口（阻塞直到关闭）
    webview.start(debug=False)


if __name__ == "__main__":
    main()
