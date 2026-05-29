"""Git Visual Manager 入口点"""

import argparse
import os
import sys
from pathlib import Path


def _load_env_if_exists() -> None:
    """加载 .env 文件（如果存在）"""
    try:
        from dotenv import load_dotenv
    except ImportError:
        return

    # 尝试多个位置
    env_paths = [
        Path.cwd() / ".env",
        Path(__file__).resolve().parents[2] / ".env",  # 项目根目录
    ]

    for env_path in env_paths:
        if env_path.exists():
            load_dotenv(env_path)
            break


def _parse_args(argv: list[str]) -> argparse.Namespace:
    """解析命令行参数

    Args:
        argv: 命令行参数列表

    Returns:
        解析后的参数
    """
    parser = argparse.ArgumentParser(
        description="Git Visual Manager - Git 仓库可视化管理工具",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  python -m git_visual                    # 使用默认配置启动
  python -m git_visual --port 8900        # 指定端口
  python -m git_visual --host 127.0.0.1   # 仅监听本地
        """,
    )

    parser.add_argument(
        "--host",
        default=os.environ.get("GIT_VISUAL_HOST", "0.0.0.0"),
        help="监听地址 (默认: 0.0.0.0)",
    )

    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("GIT_VISUAL_PORT", "8900")),
        help="监听端口 (默认: 8900)",
    )

    parser.add_argument(
        "--reload",
        action="store_true",
        default=False,
        help="启用热重载 (开发模式)",
    )

    parser.add_argument(
        "--log-level",
        default="info",
        choices=["debug", "info", "warning", "error"],
        help="日志级别 (默认: info)",
    )

    return parser.parse_args(argv)


def main() -> int:
    """主入口函数

    Returns:
        退出码
    """
    # 加载环境变量
    _load_env_if_exists()

    # 解析参数
    args = _parse_args(sys.argv[1:])

    # 导入 Web 模块（延迟导入以加快启动速度）
    from .web.app import run_web

    # 启动 Web 服务
    try:
        return run_web(
            host=args.host,
            port=args.port,
            reload=args.reload,
            log_level=args.log_level,
        )
    except KeyboardInterrupt:
        print("\n已停止服务")
        return 0
    except Exception as e:
        print(f"启动失败: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
