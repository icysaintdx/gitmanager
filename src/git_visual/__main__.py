"""Git Visual Manager 命令行入口

允许使用 python -m git_visual 启动
"""

import sys

from .main import main

if __name__ == "__main__":
    sys.exit(main())
