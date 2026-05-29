"""磁盘工具函数"""

import os
import shutil
from pathlib import Path
from typing import Optional


def dir_size(path: str) -> int:
    """计算目录大小（字节）

    Args:
        path: 目录路径

    Returns:
        目录大小（字节）
    """
    total = 0
    try:
        for dirpath, _, filenames in os.walk(path):
            for f in filenames:
                fp = os.path.join(dirpath, f)
                try:
                    total += os.path.getsize(fp)
                except OSError:
                    pass
    except OSError:
        pass
    return total


def format_bytes(size: int) -> str:
    """将字节大小转换为人类可读格式

    Args:
        size: 字节大小

    Returns:
        格式化后的字符串，如 "1.5 GB"
    """
    for unit in ['B', 'KB', 'MB', 'GB', 'TB']:
        if size < 1024.0:
            return f"{size:.2f} {unit}"
        size /= 1024.0
    return f"{size:.2f} PB"


def get_disk_usage(path: str = "C:\\") -> Optional[dict]:
    """获取磁盘使用情况

    Args:
        path: 磁盘路径（如 "C:\\"）

    Returns:
        包含 total, used, free 的字典，失败返回 None
    """
    try:
        usage = shutil.disk_usage(path)
        return {
            "total": usage.total,
            "used": usage.used,
            "free": usage.free,
            "percent": round(usage.used / usage.total * 100, 2),
        }
    except Exception:
        return None


def get_all_drives() -> list[str]:
    """获取所有可用的驱动器盘符

    Returns:
        驱动器列表，如 ["C", "D", "E"]
    """
    drives = []
    if os.name == 'nt':  # Windows
        import string
        for letter in string.ascii_uppercase:
            drive = f"{letter}:\\"
            if os.path.exists(drive):
                drives.append(letter)
    else:  # Linux/macOS
        drives.append("/")  # 根目录
    return drives


def get_drive_info() -> list[dict]:
    """获取所有驱动器信息

    Returns:
        驱动器信息列表
    """
    drives = []
    for drive_letter in get_all_drives():
        if os.name == 'nt':
            path = f"{drive_letter}:\\"
        else:
            path = drive_letter

        usage = get_disk_usage(path)
        if usage:
            drives.append({
                "letter": drive_letter,
                "path": path,
                "total": usage["total"],
                "used": usage["used"],
                "free": usage["free"],
                "percent": usage["percent"],
                "total_formatted": format_bytes(usage["total"]),
                "free_formatted": format_bytes(usage["free"]),
            })
    return drives


def safe_path(path: str) -> str:
    """规范化路径，处理 Windows 反斜杠

    Args:
        path: 原始路径

    Returns:
        规范化后的路径
    """
    return str(Path(path).resolve())


def is_git_repo(path: str) -> bool:
    """检查路径是否为 Git 仓库

    Args:
        path: 目录路径

    Returns:
        是否为 Git 仓库
    """
    git_dir = os.path.join(path, ".git")
    return os.path.isdir(git_dir)


def find_git_dir(repo_path: str) -> Optional[str]:
    """查找 .git 目录

    Args:
        repo_path: 仓库路径

    Returns:
        .git 目录路径，不存在返回 None
    """
    git_dir = os.path.join(repo_path, ".git")
    if os.path.exists(git_dir):
        return git_dir
    return None
