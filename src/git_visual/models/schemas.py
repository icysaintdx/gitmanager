"""数据模型定义"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Optional


# --- 枚举类型 ---

class SystemType(str, Enum):
    """操作系统类型"""
    WINDOWS = "windows"
    CENTOS = "centos"
    DEBIAN = "debian"
    UBUNTU = "ubuntu"
    RHEL = "rhel"
    FEDORA = "fedora"
    ALPINE = "alpine"
    LINUX = "linux"
    MACOS = "macos"
    FREEBSD = "freebsd"
    UNKNOWN = "unknown"


class TaskStatus(str, Enum):
    """任务状态"""
    IDLE = "idle"
    RUNNING = "running"
    SUCCESS = "success"
    ERROR = "error"
    CANCELLED = "cancelled"


# --- 仓库模型 ---

@dataclass
class RepoInfo:
    """Git 仓库信息"""
    path: str                       # 仓库根目录绝对路径
    path_hash: str                  # 路径的 SHA256 哈希 (用作 URL 安全 ID)
    name: str                       # 目录名
    branch_count: int = 0           # 分支数量
    commit_count: int = 0           # 提交次数
    total_size_bytes: int = 0       # .git 目录总大小
    objects_size_bytes: int = 0     # .git/objects 大小
    pack_size_bytes: int = 0        # .git/objects/pack 大小
    last_commit_date: Optional[str] = None  # 最后提交日期
    last_commit_message: Optional[str] = None  # 最后提交信息
    last_commit_author: Optional[str] = None  # 最后提交作者
    current_branch: str = "main"    # 当前分支
    is_bare: bool = False           # 是否为裸仓库
    remote_url: Optional[str] = None  # 远程仓库 URL
    repo_type: str = "project"      # 仓库类型: "project" | "home" | "bare"
    is_empty: bool = False          # 是否为空仓库 (0 提交且 0 分支, git init 后未提交)

    @staticmethod
    def generate_hash(path: str) -> str:
        """生成路径哈希"""
        return hashlib.sha256(path.encode()).hexdigest()[:16]

    def to_dict(self) -> dict:
        """转换为字典"""
        return {
            "path": self.path,
            "path_hash": self.path_hash,
            "name": self.name,
            "branch_count": self.branch_count,
            "commit_count": self.commit_count,
            "total_size_bytes": self.total_size_bytes,
            "objects_size_bytes": self.objects_size_bytes,
            "pack_size_bytes": self.pack_size_bytes,
            "last_commit_date": self.last_commit_date,
            "last_commit_message": self.last_commit_message,
            "last_commit_author": self.last_commit_author,
            "current_branch": self.current_branch,
            "is_bare": self.is_bare,
            "remote_url": self.remote_url,
            "repo_type": self.repo_type,
            "is_empty": self.is_empty,
        }


@dataclass
class CommitInfo:
    """提交信息"""
    hash: str                       # 完整 SHA
    short_hash: str                 # 前 7 位
    author: str                     # 作者
    author_email: str               # 作者邮箱
    date: str                       # ISO 8601 日期
    message: str                    # 提交信息
    parents: list[str] = field(default_factory=list)  # 父提交

    def to_dict(self) -> dict:
        return {
            "hash": self.hash,
            "short_hash": self.short_hash,
            "author": self.author,
            "author_email": self.author_email,
            "date": self.date,
            "message": self.message,
            "parents": self.parents,
        }


@dataclass
class BranchInfo:
    """分支信息"""
    name: str                       # 分支名
    is_current: bool                # 是否为当前分支
    is_remote: bool                 # 是否为远程分支
    last_commit_hash: str = ""      # 最后提交哈希
    last_commit_date: str = ""      # 最后提交日期
    last_commit_message: str = ""   # 最后提交信息

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "is_current": self.is_current,
            "is_remote": self.is_remote,
            "last_commit_hash": self.last_commit_hash,
            "last_commit_date": self.last_commit_date,
            "last_commit_message": self.last_commit_message,
        }


@dataclass
class SizeBreakdown:
    """空间占用明细"""
    total_bytes: int = 0
    objects_bytes: int = 0
    pack_bytes: int = 0
    refs_bytes: int = 0
    logs_bytes: int = 0
    hooks_bytes: int = 0
    other_bytes: int = 0
    packfile_count: int = 0
    loose_object_count: int = 0

    def to_dict(self) -> dict:
        return {
            "total_bytes": self.total_bytes,
            "objects_bytes": self.objects_bytes,
            "pack_bytes": self.pack_bytes,
            "refs_bytes": self.refs_bytes,
            "logs_bytes": self.logs_bytes,
            "hooks_bytes": self.hooks_bytes,
            "other_bytes": self.other_bytes,
            "packfile_count": self.packfile_count,
            "loose_object_count": self.loose_object_count,
        }


@dataclass
class TimelineEntry:
    """时间线条目"""
    date: str                       # YYYY-MM-DD
    commit_count: int = 0
    additions: int = 0
    deletions: int = 0

    def to_dict(self) -> dict:
        return {
            "date": self.date,
            "commit_count": self.commit_count,
            "additions": self.additions,
            "deletions": self.deletions,
        }


# --- SSH 模型 ---

@dataclass
class SSHConfig:
    """SSH 连接配置"""
    host: str
    port: int = 22
    username: str = "root"
    password: Optional[str] = None
    private_key_path: Optional[str] = None
    private_key_passphrase: Optional[str] = None
    # 代理配置 (HTTP / SOCKS5)
    proxy_type: Optional[str] = None        # None | "http" | "socks5"
    proxy_host: Optional[str] = None
    proxy_port: Optional[int] = None
    proxy_username: Optional[str] = None
    proxy_password: Optional[str] = None
    # 跳板机配置 (ProxyJump)
    jump_host: Optional[str] = None
    jump_port: int = 22
    jump_username: Optional[str] = None
    jump_password: Optional[str] = None
    jump_private_key_path: Optional[str] = None

    def to_dict(self) -> dict:
        return {
            "host": self.host,
            "port": self.port,
            "username": self.username,
            # 不返回密码和密钥
            "proxy_type": self.proxy_type,
            "proxy_host": self.proxy_host,
            "proxy_port": self.proxy_port,
            "proxy_username": self.proxy_username,
            "jump_host": self.jump_host,
            "jump_port": self.jump_port,
            "jump_username": self.jump_username,
            # 不返回代理/跳板机密码与密钥
        }


@dataclass
class SSHSession:
    """SSH 会话"""
    session_id: str
    config: SSHConfig
    system_type: SystemType = SystemType.UNKNOWN
    connected: bool = False
    connected_at: Optional[str] = None
    last_activity: Optional[str] = None

    def to_dict(self) -> dict:
        return {
            "session_id": self.session_id,
            "config": self.config.to_dict(),
            "system_type": self.system_type.value,
            "connected": self.connected,
            "connected_at": self.connected_at,
            "last_activity": self.last_activity,
        }


# --- 扫描/任务模型 ---

@dataclass
class ScanProgress:
    """扫描进度"""
    status: TaskStatus = TaskStatus.IDLE
    drives_scanned: int = 0
    drives_total: int = 0
    current_drive: str = ""
    repos_found: int = 0
    current_path: str = ""
    error: Optional[str] = None
    started_at: Optional[str] = None
    finished_at: Optional[str] = None

    def to_dict(self) -> dict:
        return {
            "status": self.status.value,
            "drives_scanned": self.drives_scanned,
            "drives_total": self.drives_total,
            "current_drive": self.current_drive,
            "repos_found": self.repos_found,
            "current_path": self.current_path,
            "error": self.error,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
        }


@dataclass
class ManagementTask:
    """管理任务"""
    task_id: str
    repo_path_hash: str
    operation: str                  # "gc" | "clean" | "delete" | "migrate"
    status: TaskStatus = TaskStatus.IDLE
    output: list[str] = field(default_factory=list)
    error: Optional[str] = None
    started_at: Optional[str] = None
    finished_at: Optional[str] = None
    extra: dict = field(default_factory=dict)  # 额外参数

    def to_dict(self) -> dict:
        return {
            "task_id": self.task_id,
            "repo_path_hash": self.repo_path_hash,
            "operation": self.operation,
            "status": self.status.value,
            "output": self.output,
            "error": self.error,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
        }


@dataclass
class SystemSummary:
    """系统汇总"""
    total_repos: int = 0
    total_size_bytes: int = 0
    total_commits: int = 0
    total_branches: int = 0
    largest_repo: Optional[str] = None
    largest_repo_size: int = 0

    def to_dict(self) -> dict:
        return {
            "total_repos": self.total_repos,
            "total_size_bytes": self.total_size_bytes,
            "total_commits": self.total_commits,
            "total_branches": self.total_branches,
            "largest_repo": self.largest_repo,
            "largest_repo_size": self.largest_repo_size,
        }


@dataclass
class RepoBackup:
    """仓库备份信息"""
    version: str = "1.0"
    created_at: str = ""
    repos: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "version": self.version,
            "created_at": self.created_at,
            "repo_count": len(self.repos),
            "repos": self.repos,
        }

    @classmethod
    def from_dict(cls, data: dict) -> 'RepoBackup':
        return cls(
            version=data.get("version", "1.0"),
            created_at=data.get("created_at", ""),
            repos=data.get("repos", []),
        )


@dataclass
class ProjectDetails:
    """项目详细信息"""
    path_hash: str = ""
    file_count: int = 0
    dir_count: int = 0
    total_lines: int = 0
    languages: dict = field(default_factory=dict)  # 语言 -> 行数
    file_tree: str = ""  # 目录树文本
    readme_content: str = ""  # README 内容
    last_scan: str = ""  # 最后扫描时间

    def to_dict(self) -> dict:
        return {
            "path_hash": self.path_hash,
            "file_count": self.file_count,
            "dir_count": self.dir_count,
            "total_lines": self.total_lines,
            "languages": self.languages,
            "file_tree": self.file_tree,
            "readme_content": self.readme_content,
            "last_scan": self.last_scan,
        }


# --- 辅助函数 ---

def now_iso() -> str:
    """获取当前时间的 ISO 格式"""
    return datetime.now().isoformat()


def generate_task_id() -> str:
    """生成任务 ID"""
    import uuid
    return str(uuid.uuid4())[:8]


def generate_session_id() -> str:
    """生成会话 ID"""
    import uuid
    return str(uuid.uuid4())[:12]
