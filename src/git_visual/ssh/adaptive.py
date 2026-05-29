"""远程操作系统检测与命令适配"""

import paramiko

from ..models.schemas import SystemType


def detect_remote_os(client: paramiko.SSHClient) -> SystemType:
    """检测远程操作系统类型

    通过执行多个轻量级检测命令来识别远程系统。

    Args:
        client: SSH 客户端

    Returns:
        系统类型
    """
    detection_commands = [
        # 检测 1: /etc/os-release (Linux 标准)
        ("cat /etc/os-release 2>/dev/null", _parse_os_release),
        # 检测 2: uname -s (通用)
        ("uname -s 2>/dev/null", _parse_uname),
        # 检测 3: Windows ver 命令
        ("ver 2>/dev/null", _parse_windows_ver),
        # 检测 4: /etc/issue (备用)
        ("cat /etc/issue 2>/dev/null", _parse_etc_issue),
    ]

    for cmd, parser in detection_commands:
        try:
            _, stdout, _ = client.exec_command(cmd, timeout=10)
            output = stdout.read().decode("utf-8", errors="replace").strip()
            if output:
                result = parser(output)
                if result != SystemType.UNKNOWN:
                    return result
        except Exception:
            continue

    return SystemType.UNKNOWN


def _parse_os_release(content: str) -> SystemType:
    """解析 /etc/os-release 文件

    Args:
        content: 文件内容

    Returns:
        系统类型
    """
    content_lower = content.lower()

    # CentOS / RHEL
    if "centos" in content_lower:
        return SystemType.CENTOS
    if "rhel" in content_lower or "red hat" in content_lower:
        return SystemType.RHEL

    # Debian 系
    if "debian" in content_lower:
        return SystemType.DEBIAN
    if "ubuntu" in content_lower:
        return SystemType.UBUNTU

    # 其他 Linux
    if "fedora" in content_lower:
        return SystemType.FEDORA
    if "alpine" in content_lower:
        return SystemType.ALPINE
    if "linux" in content_lower:
        return SystemType.LINUX

    return SystemType.UNKNOWN


def _parse_uname(content: str) -> SystemType:
    """解析 uname -s 输出

    Args:
        content: uname 输出

    Returns:
        系统类型
    """
    content_lower = content.lower().strip()

    if "linux" in content_lower:
        return SystemType.LINUX
    if "darwin" in content_lower:
        return SystemType.MACOS
    if "freebsd" in content_lower:
        return SystemType.FREEBSD
    if "cygwin" in content_lower or "mingw" in content_lower or "msys" in content_lower:
        return SystemType.WINDOWS

    return SystemType.UNKNOWN


def _parse_windows_ver(content: str) -> SystemType:
    """解析 Windows ver 命令输出

    Args:
        content: ver 命令输出

    Returns:
        系统类型
    """
    content_lower = content.lower()
    if "windows" in content_lower or "microsoft" in content_lower:
        return SystemType.WINDOWS
    return SystemType.UNKNOWN


def _parse_etc_issue(content: str) -> SystemType:
    """解析 /etc/issue 文件

    Args:
        content: 文件内容

    Returns:
        系统类型
    """
    content_lower = content.lower()

    if "centos" in content_lower:
        return SystemType.CENTOS
    if "debian" in content_lower:
        return SystemType.DEBIAN
    if "ubuntu" in content_lower:
        return SystemType.UBUNTU
    if "linux" in content_lower:
        return SystemType.LINUX

    return SystemType.UNKNOWN


def get_system_info(client: paramiko.SSHClient) -> dict:
    """获取远程系统详细信息（含内存、磁盘、CPU、运行时间）

    Args:
        client: SSH 客户端

    Returns:
        系统信息字典
    """
    info = {
        "system_type": SystemType.UNKNOWN.value,
        "hostname": "",
        "kernel": "",
        "arch": "",
        "uptime": "",
        "cpu_cores": 0,
        "memory_total_mb": 0,
        "memory_used_mb": 0,
        "memory_percent": 0,
        "disk_total": "",
        "disk_used": "",
        "disk_avail": "",
        "disk_percent": "",
    }

    # 检测系统类型
    info["system_type"] = detect_remote_os(client).value

    def _run(cmd: str) -> str:
        try:
            _, stdout, _ = client.exec_command(cmd, timeout=8)
            return stdout.read().decode("utf-8", errors="replace").strip()
        except Exception:
            return ""

    # 基础信息
    info["hostname"] = _run("hostname 2>/dev/null")
    info["kernel"] = _run("uname -r 2>/dev/null")
    info["arch"] = _run("uname -m 2>/dev/null")

    # 运行时间
    uptime_raw = _run("uptime -p 2>/dev/null || uptime 2>/dev/null")
    info["uptime"] = uptime_raw

    # CPU 核心数
    cpu_str = _run("nproc 2>/dev/null || grep -c ^processor /proc/cpuinfo 2>/dev/null")
    try:
        info["cpu_cores"] = int(cpu_str)
    except (ValueError, TypeError):
        info["cpu_cores"] = 0

    # 内存信息
    mem_raw = _run("free -m 2>/dev/null")
    if mem_raw:
        for line in mem_raw.splitlines():
            if line.lower().startswith("mem:"):
                parts = line.split()
                if len(parts) >= 3:
                    try:
                        info["memory_total_mb"] = int(parts[1])
                        info["memory_used_mb"] = int(parts[2])
                        if info["memory_total_mb"] > 0:
                            info["memory_percent"] = round(info["memory_used_mb"] / info["memory_total_mb"] * 100)
                    except (ValueError, IndexError):
                        pass
                break

    # 磁盘信息（根分区）
    disk_raw = _run("df -h / 2>/dev/null")
    if disk_raw:
        lines = disk_raw.splitlines()
        if len(lines) >= 2:
            parts = lines[1].split()
            if len(parts) >= 5:
                info["disk_total"] = parts[1]
                info["disk_used"] = parts[2]
                info["disk_avail"] = parts[3]
                info["disk_percent"] = parts[4]

    return info


def is_command_available(client: paramiko.SSHClient, command: str) -> bool:
    """检查远程系统是否有指定命令

    Args:
        client: SSH 客户端
        command: 命令名称

    Returns:
        命令是否可用
    """
    try:
        _, stdout, _ = client.exec_command(f"which {command} 2>/dev/null || command -v {command} 2>/dev/null", timeout=5)
        output = stdout.read().decode("utf-8", errors="replace").strip()
        return bool(output)
    except Exception:
        return False
