"""Git Visual Manager 启动器

PyInstaller 打包用的入口点，避免相对导入问题
"""

import sys
import os

# 确保 src 目录在 Python 路径中
if getattr(sys, 'frozen', False):
    # 打包后的环境
    base_dir = sys._MEIPASS
else:
    # 开发环境
    base_dir = os.path.dirname(os.path.abspath(__file__))
    src_dir = os.path.join(base_dir, 'src')
    if os.path.exists(src_dir):
        sys.path.insert(0, src_dir)

# 导入并运行主程序
from git_visual.main import main

if __name__ == "__main__":
    sys.exit(main())
