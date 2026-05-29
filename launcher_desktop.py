"""Git Visual Manager 桌面版启动器

PyInstaller 打包用的入口点
"""

import sys
import os

# 确保 src 目录在 Python 路径中
if getattr(sys, 'frozen', False):
    base_dir = sys._MEIPASS
else:
    base_dir = os.path.dirname(os.path.abspath(__file__))
    src_dir = os.path.join(base_dir, 'src')
    if os.path.exists(src_dir):
        sys.path.insert(0, src_dir)

from git_visual.desktop import main

if __name__ == "__main__":
    main()
