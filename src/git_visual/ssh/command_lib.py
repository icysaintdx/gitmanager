"""多系统命令库

根据操作系统类型提供对应的 shell 命令模板。
支持的系统: Windows, CentOS, Debian, Ubuntu, RHEL, Fedora, Alpine, Linux, macOS, FreeBSD
"""

from ..models.schemas import SystemType


# 命令模板中的占位符:
#   {path}      - 仓库路径
#   {target}    - 目标路径（用于迁移）
#   {depth}     - 深度
#   {search_path} - 搜索路径
#   {since}     - 日期过滤

COMMAND_LIBRARY: dict[str, dict[SystemType, str]] = {

    # --- 仓库发现 ---
    "find_git_repos": {
        SystemType.LINUX:   "find {search_path} -maxdepth {depth} -name '.git' -type d 2>/dev/null",
        SystemType.CENTOS:  "find {search_path} -maxdepth {depth} -name '.git' -type d 2>/dev/null",
        SystemType.DEBIAN:  "find {search_path} -maxdepth {depth} -name '.git' -type d 2>/dev/null",
        SystemType.UBUNTU:  "find {search_path} -maxdepth {depth} -name '.git' -type d 2>/dev/null",
        SystemType.RHEL:    "find {search_path} -maxdepth {depth} -name '.git' -type d 2>/dev/null",
        SystemType.FEDORA:  "find {search_path} -maxdepth {depth} -name '.git' -type d 2>/dev/null",
        SystemType.ALPINE:  "find {search_path} -maxdepth {depth} -name '.git' -type d 2>/dev/null",
        SystemType.MACOS:   "find {search_path} -maxdepth {depth} -name '.git' -type d 2>/dev/null",
        SystemType.FREEBSD: "find {search_path} -maxdepth {depth} -name '.git' -type d 2>/dev/null",
        SystemType.WINDOWS: 'cmd /c "dir /s /b /ad {search_path}\\.git 2>nul"',
    },

    # --- 目录大小 ---
    "dir_size": {
        SystemType.LINUX:   "du -sb {path} 2>/dev/null | cut -f1",
        SystemType.CENTOS:  "du -sb {path} 2>/dev/null | cut -f1",
        SystemType.DEBIAN:  "du -sb {path} 2>/dev/null | cut -f1",
        SystemType.UBUNTU:  "du -sb {path} 2>/dev/null | cut -f1",
        SystemType.RHEL:    "du -sb {path} 2>/dev/null | cut -f1",
        SystemType.FEDORA:  "du -sb {path} 2>/dev/null | cut -f1",
        SystemType.ALPINE:  "du -sb {path} 2>/dev/null | cut -f1",
        SystemType.MACOS:   "du -sk {path} 2>/dev/null | cut -f1",  # macOS du -s 输出 KB
        SystemType.FREEBSD: "du -sb {path} 2>/dev/null | cut -f1",
        SystemType.WINDOWS: 'powershell -Command "(Get-ChildItem -Recurse -Force \'{path}\' | Measure-Object -Property Length -Sum).Sum"',
    },

    # --- Git 提交日志 ---
    "git_commit_log": {
        SystemType.LINUX:   "git -C {path} log --pretty=format:'%H|%h|%an|%ae|%aI|%s' -n {depth}",
        SystemType.CENTOS:  "git -C {path} log --pretty=format:'%H|%h|%an|%ae|%aI|%s' -n {depth}",
        SystemType.DEBIAN:  "git -C {path} log --pretty=format:'%H|%h|%an|%ae|%aI|%s' -n {depth}",
        SystemType.UBUNTU:  "git -C {path} log --pretty=format:'%H|%h|%an|%ae|%aI|%s' -n {depth}",
        SystemType.RHEL:    "git -C {path} log --pretty=format:'%H|%h|%an|%ae|%aI|%s' -n {depth}",
        SystemType.FEDORA:  "git -C {path} log --pretty=format:'%H|%h|%an|%ae|%aI|%s' -n {depth}",
        SystemType.ALPINE:  "git -C {path} log --pretty=format:'%H|%h|%an|%ae|%aI|%s' -n {depth}",
        SystemType.MACOS:   "git -C {path} log --pretty=format:'%H|%h|%an|%ae|%aI|%s' -n {depth}",
        SystemType.FREEBSD: "git -C {path} log --pretty=format:'%H|%h|%an|%ae|%aI|%s' -n {depth}",
        SystemType.WINDOWS: 'git -C {path} log --pretty=format:"%H^%h^%an^%ae^%aI^%s" -n {depth}',
    },

    # --- Git 分支列表 ---
    "git_branch_list": {
        SystemType.LINUX:   "git -C {path} for-each-ref --format='%(refname:short)|%(objectname:short)|%(authordate:iso)|%(subject)' refs/heads/ refs/remotes/",
        SystemType.CENTOS:  "git -C {path} for-each-ref --format='%(refname:short)|%(objectname:short)|%(authordate:iso)|%(subject)' refs/heads/ refs/remotes/",
        SystemType.DEBIAN:  "git -C {path} for-each-ref --format='%(refname:short)|%(objectname:short)|%(authordate:iso)|%(subject)' refs/heads/ refs/remotes/",
        SystemType.UBUNTU:  "git -C {path} for-each-ref --format='%(refname:short)|%(objectname:short)|%(authordate:iso)|%(subject)' refs/heads/ refs/remotes/",
        SystemType.RHEL:    "git -C {path} for-each-ref --format='%(refname:short)|%(objectname:short)|%(authordate:iso)|%(subject)' refs/heads/ refs/remotes/",
        SystemType.FEDORA:  "git -C {path} for-each-ref --format='%(refname:short)|%(objectname:short)|%(authordate:iso)|%(subject)' refs/heads/ refs/remotes/",
        SystemType.ALPINE:  "git -C {path} for-each-ref --format='%(refname:short)|%(objectname:short)|%(authordate:iso)|%(subject)' refs/heads/ refs/remotes/",
        SystemType.MACOS:   "git -C {path} for-each-ref --format='%(refname:short)|%(objectname:short)|%(authordate:iso)|%(subject)' refs/heads/ refs/remotes/",
        SystemType.FREEBSD: "git -C {path} for-each-ref --format='%(refname:short)|%(objectname:short)|%(authordate:iso)|%(subject)' refs/heads/ refs/remotes/",
        SystemType.WINDOWS: 'git -C {path} for-each-ref --format="%(refname:short)^%(objectname:short)^%(authordate:iso)^%(subject)" refs/heads/ refs/remotes/',
    },

    # --- Git 提交数量 ---
    "git_commit_count": {
        SystemType.LINUX:   "git -C {path} rev-list --count HEAD 2>/dev/null || echo 0",
        SystemType.CENTOS:  "git -C {path} rev-list --count HEAD 2>/dev/null || echo 0",
        SystemType.DEBIAN:  "git -C {path} rev-list --count HEAD 2>/dev/null || echo 0",
        SystemType.UBUNTU:  "git -C {path} rev-list --count HEAD 2>/dev/null || echo 0",
        SystemType.RHEL:    "git -C {path} rev-list --count HEAD 2>/dev/null || echo 0",
        SystemType.FEDORA:  "git -C {path} rev-list --count HEAD 2>/dev/null || echo 0",
        SystemType.ALPINE:  "git -C {path} rev-list --count HEAD 2>/dev/null || echo 0",
        SystemType.MACOS:   "git -C {path} rev-list --count HEAD 2>/dev/null || echo 0",
        SystemType.FREEBSD: "git -C {path} rev-list --count HEAD 2>/dev/null || echo 0",
        SystemType.WINDOWS: "git -C {path} rev-list --count HEAD 2>nul || echo 0",
    },

    # --- Git GC 压缩 ---
    "git_gc": {
        SystemType.LINUX:   "git -C {path} gc --aggressive --prune=now 2>&1",
        SystemType.CENTOS:  "git -C {path} gc --aggressive --prune=now 2>&1",
        SystemType.DEBIAN:  "git -C {path} gc --aggressive --prune=now 2>&1",
        SystemType.UBUNTU:  "git -C {path} gc --aggressive --prune=now 2>&1",
        SystemType.RHEL:    "git -C {path} gc --aggressive --prune=now 2>&1",
        SystemType.FEDORA:  "git -C {path} gc --aggressive --prune=now 2>&1",
        SystemType.ALPINE:  "git -C {path} gc --aggressive --prune=now 2>&1",
        SystemType.MACOS:   "git -C {path} gc --aggressive --prune=now 2>&1",
        SystemType.FREEBSD: "git -C {path} gc --aggressive --prune=now 2>&1",
        SystemType.WINDOWS: "git -C {path} gc --aggressive --prune=now 2>&1",
    },

    # --- Git Clean 清理 ---
    "git_clean": {
        SystemType.LINUX:   "git -C {path} clean -fd 2>&1 && git -C {path} remote prune origin 2>&1",
        SystemType.CENTOS:  "git -C {path} clean -fd 2>&1 && git -C {path} remote prune origin 2>&1",
        SystemType.DEBIAN:  "git -C {path} clean -fd 2>&1 && git -C {path} remote prune origin 2>&1",
        SystemType.UBUNTU:  "git -C {path} clean -fd 2>&1 && git -C {path} remote prune origin 2>&1",
        SystemType.RHEL:    "git -C {path} clean -fd 2>&1 && git -C {path} remote prune origin 2>&1",
        SystemType.FEDORA:  "git -C {path} clean -fd 2>&1 && git -C {path} remote prune origin 2>&1",
        SystemType.ALPINE:  "git -C {path} clean -fd 2>&1 && git -C {path} remote prune origin 2>&1",
        SystemType.MACOS:   "git -C {path} clean -fd 2>&1 && git -C {path} remote prune origin 2>&1",
        SystemType.FREEBSD: "git -C {path} clean -fd 2>&1 && git -C {path} remote prune origin 2>&1",
        SystemType.WINDOWS: "git -C {path} clean -fd 2>&1 && git -C {path} remote prune origin 2>&1",
    },

    # --- Git Reflog 过期 ---
    "git_reflog_expire": {
        SystemType.LINUX:   "git -C {path} reflog expire --expire=now --all 2>&1 && git -C {path} gc --prune=now 2>&1",
        SystemType.CENTOS:  "git -C {path} reflog expire --expire=now --all 2>&1 && git -C {path} gc --prune=now 2>&1",
        SystemType.DEBIAN:  "git -C {path} reflog expire --expire=now --all 2>&1 && git -C {path} gc --prune=now 2>&1",
        SystemType.UBUNTU:  "git -C {path} reflog expire --expire=now --all 2>&1 && git -C {path} gc --prune=now 2>&1",
        SystemType.RHEL:    "git -C {path} reflog expire --expire=now --all 2>&1 && git -C {path} gc --prune=now 2>&1",
        SystemType.FEDORA:  "git -C {path} reflog expire --expire=now --all 2>&1 && git -C {path} gc --prune=now 2>&1",
        SystemType.ALPINE:  "git -C {path} reflog expire --expire=now --all 2>&1 && git -C {path} gc --prune=now 2>&1",
        SystemType.MACOS:   "git -C {path} reflog expire --expire=now --all 2>&1 && git -C {path} gc --prune=now 2>&1",
        SystemType.FREEBSD: "git -C {path} reflog expire --expire=now --all 2>&1 && git -C {path} gc --prune=now 2>&1",
        SystemType.WINDOWS: "git -C {path} reflog expire --expire=now --all 2>&1 && git -C {path} gc --prune=now 2>&1",
    },

    # --- 磁盘信息 ---
    "disk_usage": {
        SystemType.LINUX:   "df -h {path} 2>/dev/null",
        SystemType.CENTOS:  "df -h {path} 2>/dev/null",
        SystemType.DEBIAN:  "df -h {path} 2>/dev/null",
        SystemType.UBUNTU:  "df -h {path} 2>/dev/null",
        SystemType.RHEL:    "df -h {path} 2>/dev/null",
        SystemType.FEDORA:  "df -h {path} 2>/dev/null",
        SystemType.ALPINE:  "df -h {path} 2>/dev/null",
        SystemType.MACOS:   "df -h {path} 2>/dev/null",
        SystemType.FREEBSD: "df -h {path} 2>/dev/null",
        SystemType.WINDOWS: 'powershell -Command "Get-PSDrive | Select-Object Name,Used,Free | Format-Table -AutoSize"',
    },

    # --- 目录迁移 ---
    "move_directory": {
        SystemType.LINUX:   "mv {path} {target}",
        SystemType.CENTOS:  "mv {path} {target}",
        SystemType.DEBIAN:  "mv {path} {target}",
        SystemType.UBUNTU:  "mv {path} {target}",
        SystemType.RHEL:    "mv {path} {target}",
        SystemType.FEDORA:  "mv {path} {target}",
        SystemType.ALPINE:  "mv {path} {target}",
        SystemType.MACOS:   "mv {path} {target}",
        SystemType.FREEBSD: "mv {path} {target}",
        SystemType.WINDOWS: "powershell -Command \"Move-Item -Path '{path}' -Destination '{target}' -Force\"",
    },

    # --- 目录删除 ---
    "delete_directory": {
        SystemType.LINUX:   "rm -rf {path}",
        SystemType.CENTOS:  "rm -rf {path}",
        SystemType.DEBIAN:  "rm -rf {path}",
        SystemType.UBUNTU:  "rm -rf {path}",
        SystemType.RHEL:    "rm -rf {path}",
        SystemType.FEDORA:  "rm -rf {path}",
        SystemType.ALPINE:  "rm -rf {path}",
        SystemType.MACOS:   "rm -rf {path}",
        SystemType.FREEBSD: "rm -rf {path}",
        SystemType.WINDOWS: "powershell -Command \"Remove-Item -Path '{path}' -Recurse -Force\"",
    },

    # --- 当前分支 ---
    "git_current_branch": {
        SystemType.LINUX:   "git -C {path} branch --show-current 2>/dev/null",
        SystemType.CENTOS:  "git -C {path} branch --show-current 2>/dev/null",
        SystemType.DEBIAN:  "git -C {path} branch --show-current 2>/dev/null",
        SystemType.UBUNTU:  "git -C {path} branch --show-current 2>/dev/null",
        SystemType.RHEL:    "git -C {path} branch --show-current 2>/dev/null",
        SystemType.FEDORA:  "git -C {path} branch --show-current 2>/dev/null",
        SystemType.ALPINE:  "git -C {path} branch --show-current 2>/dev/null",
        SystemType.MACOS:   "git -C {path} branch --show-current 2>/dev/null",
        SystemType.FREEBSD: "git -C {path} branch --show-current 2>/dev/null",
        SystemType.WINDOWS: "git -C {path} branch --show-current 2>nul",
    },

    # --- 远程 URL ---
    "git_remote_url": {
        SystemType.LINUX:   "git -C {path} remote get-url origin 2>/dev/null",
        SystemType.CENTOS:  "git -C {path} remote get-url origin 2>/dev/null",
        SystemType.DEBIAN:  "git -C {path} remote get-url origin 2>/dev/null",
        SystemType.UBUNTU:  "git -C {path} remote get-url origin 2>/dev/null",
        SystemType.RHEL:    "git -C {path} remote get-url origin 2>/dev/null",
        SystemType.FEDORA:  "git -C {path} remote get-url origin 2>/dev/null",
        SystemType.ALPINE:  "git -C {path} remote get-url origin 2>/dev/null",
        SystemType.MACOS:   "git -C {path} remote get-url origin 2>/dev/null",
        SystemType.FREEBSD: "git -C {path} remote get-url origin 2>/dev/null",
        SystemType.WINDOWS: "git -C {path} remote get-url origin 2>nul",
    },

    # --- 最后提交信息 ---
    "git_last_commit": {
        SystemType.LINUX:   "git -C {path} log -1 --pretty=format:'%aI|%s|%an' 2>/dev/null",
        SystemType.CENTOS:  "git -C {path} log -1 --pretty=format:'%aI|%s|%an' 2>/dev/null",
        SystemType.DEBIAN:  "git -C {path} log -1 --pretty=format:'%aI|%s|%an' 2>/dev/null",
        SystemType.UBUNTU:  "git -C {path} log -1 --pretty=format:'%aI|%s|%an' 2>/dev/null",
        SystemType.RHEL:    "git -C {path} log -1 --pretty=format:'%aI|%s|%an' 2>/dev/null",
        SystemType.FEDORA:  "git -C {path} log -1 --pretty=format:'%aI|%s|%an' 2>/dev/null",
        SystemType.ALPINE:  "git -C {path} log -1 --pretty=format:'%aI|%s|%an' 2>/dev/null",
        SystemType.MACOS:   "git -C {path} log -1 --pretty=format:'%aI|%s|%an' 2>/dev/null",
        SystemType.FREEBSD: "git -C {path} log -1 --pretty=format:'%aI|%s|%an' 2>/dev/null",
        SystemType.WINDOWS: 'git -C {path} log -1 --pretty=format:"%aI^%s^%an" 2>nul',
    },
}


def get_command(operation: str, system_type: SystemType, **kwargs) -> str:
    """获取对应操作和系统的命令

    Args:
        operation: 操作名称
        system_type: 系统类型
        **kwargs: 命令模板参数

    Returns:
        格式化后的命令字符串

    Raises:
        ValueError: 未知的操作类型
    """
    ops = COMMAND_LIBRARY.get(operation)
    if not ops:
        raise ValueError(f"未知的操作类型: {operation}")

    # 优先使用特定系统，回退到通用 Linux
    template = ops.get(system_type) or ops.get(SystemType.LINUX)
    if not template:
        raise ValueError(f"不支持的系统类型: {system_type} 用于操作: {operation}")

    return template.format(**kwargs)


def list_operations() -> list[str]:
    """列出所有支持的操作

    Returns:
        操作名称列表
    """
    return list(COMMAND_LIBRARY.keys())


def list_supported_systems() -> list[str]:
    """列出所有支持的系统类型

    Returns:
        系统类型列表
    """
    return [s.value for s in SystemType]
