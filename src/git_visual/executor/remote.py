"""远程 Git 命令执行器（通过 SSH）"""

from typing import Optional

from ..models.schemas import SystemType, CommitInfo, BranchInfo
from ..ssh.connection import SSHConnectionManager
from ..ssh.command_lib import get_command


class RemoteGitExecutor:
    """通过 SSH 执行远程 Git 管理操作"""

    def __init__(self, ssh_manager: SSHConnectionManager, session_id: str):
        """初始化远程执行器

        Args:
            ssh_manager: SSH 连接管理器
            session_id: 会话 ID
        """
        self._mgr = ssh_manager
        self._session_id = session_id

        # 获取系统类型
        session = ssh_manager.get_session(session_id)
        self._system_type = session.system_type if session else SystemType.LINUX

    def _exec(self, operation: str, timeout: int = 60, **kwargs) -> tuple[int, str, str]:
        """执行远程命令

        Args:
            operation: 操作名称
            timeout: 超时时间
            **kwargs: 命令模板参数

        Returns:
            (exit_code, stdout, stderr) 元组
        """
        cmd = get_command(operation, self._system_type, **kwargs)
        return self._mgr.execute(self._session_id, cmd, timeout=timeout)

    def scan_repos(self, search_path: str = "/", max_depth: int = 4) -> list[str]:
        """扫描远程仓库

        Args:
            search_path: 搜索路径
            max_depth: 最大深度

        Returns:
            仓库路径列表
        """
        code, out, err = self._exec("find_git_repos", search_path=search_path, depth=max_depth, timeout=300)
        if code != 0:
            raise RuntimeError(f"扫描失败: {err}")

        # 解析输出
        git_dirs = [line.strip() for line in out.splitlines() if line.strip()]

        # 转换为仓库根路径
        repos = []
        for d in git_dirs:
            # 处理 Linux 和 Windows 路径
            if "/.git" in d:
                repo_path = d.rsplit("/.git", 1)[0]
            elif "\\.git" in d:
                repo_path = d.rsplit("\\.git", 1)[0]
            else:
                repo_path = d
            repos.append(repo_path)

        return repos

    def get_repo_size(self, path: str) -> int:
        """获取仓库大小

        Args:
            path: 仓库路径

        Returns:
            大小（字节）
        """
        code, out, _ = self._exec("dir_size", path=path)
        try:
            # macOS du 输出 KB，需要转换
            size = int(out.strip())
            if self._system_type == SystemType.MACOS:
                size *= 1024
            return size
        except ValueError:
            return 0

    def get_commit_log(self, path: str, depth: int = 100, offset: int = 0) -> list[dict]:
        """获取提交日志

        Args:
            path: 仓库路径
            depth: 返回数量
            offset: 跳过数量

        Returns:
            提交信息列表
        """
        skip_part = f" --skip={offset}" if offset > 0 else ""
        limit_part = f" -n {depth}" if depth > 0 else ""
        if self._system_type == SystemType.WINDOWS:
            cmd = f'git -C {path} log --pretty=format:"%H^%h^%an^%ae^%aI^%s"{limit_part}{skip_part}'
        else:
            cmd = f"git -C {path} log --pretty=format:'%H|%h|%an|%ae|%aI|%s'{limit_part}{skip_part}"
        code, out, _ = self._mgr.execute(self._session_id, cmd, timeout=60)

        commits = []
        if not out.strip():
            return commits

        # 检测分隔符（Linux 用 |，Windows 用 ^）
        first_line = out.splitlines()[0] if out.splitlines() else ""
        delimiter = "^" if "^" in first_line else "|"

        for line in out.splitlines():
            parts = line.split(delimiter, 5)
            if len(parts) >= 6:
                commits.append({
                    "hash": parts[0],
                    "short_hash": parts[1],
                    "author": parts[2],
                    "author_email": parts[3],
                    "date": parts[4],
                    "message": parts[5],
                })
        return commits

    def get_branches(self, path: str) -> list[dict]:
        """获取分支列表

        Args:
            path: 仓库路径

        Returns:
            分支信息列表
        """
        code, out, _ = self._exec("git_branch_list", path=path)

        branches = []
        if not out.strip():
            return branches

        # 检测分隔符
        first_line = out.splitlines()[0] if out.splitlines() else ""
        delimiter = "^" if "^" in first_line else "|"

        # 获取当前分支
        current_branch = self.get_current_branch(path)

        for line in out.splitlines():
            parts = line.split(delimiter, 4)
            if len(parts) >= 4:
                name = parts[0]
                is_remote = name.startswith("origin/") or name.startswith("remotes/")
                is_current = (not is_remote) and (name == current_branch)

                branches.append({
                    "name": name,
                    "is_current": is_current,
                    "is_remote": is_remote,
                    "last_commit_hash": parts[1],
                    "last_commit_date": parts[2],
                    "last_commit_message": parts[3],
                })
        return branches

    def get_commit_count(self, path: str) -> int:
        """获取提交数量

        Args:
            path: 仓库路径

        Returns:
            提交数量
        """
        code, out, _ = self._exec("git_commit_count", path=path)
        try:
            return int(out.strip())
        except ValueError:
            return 0

    def get_current_branch(self, path: str) -> str:
        """获取当前分支

        Args:
            path: 仓库路径

        Returns:
            分支名
        """
        code, out, _ = self._exec("git_current_branch", path=path)
        return out.strip() or "HEAD"

    def get_remote_url(self, path: str) -> Optional[str]:
        """获取远程 URL

        Args:
            path: 仓库路径

        Returns:
            远程 URL，不存在返回 None
        """
        code, out, _ = self._exec("git_remote_url", path=path)
        url = out.strip()
        return url if url else None

    def get_last_commit(self, path: str) -> Optional[dict]:
        """获取最后提交信息

        Args:
            path: 仓库路径

        Returns:
            提交信息字典
        """
        code, out, _ = self._exec("git_last_commit", path=path)
        if not out.strip():
            return None

        # 检测分隔符
        delimiter = "^" if "^" in out else "|"
        parts = out.split(delimiter, 2)

        if len(parts) >= 3:
            return {
                "date": parts[0],
                "message": parts[1],
                "author": parts[2],
            }
        return None

    def run_gc(self, path: str) -> list[str]:
        """执行 GC 压缩

        Args:
            path: 仓库路径

        Returns:
            执行输出
        """
        code, out, err = self._exec("git_gc", path=path, timeout=600)
        return [out.strip() or err.strip() or "GC 完成"]

    def run_clean(self, path: str) -> list[str]:
        """执行清理

        Args:
            path: 仓库路径

        Returns:
            执行输出
        """
        code, out, err = self._exec("git_clean", path=path)
        return [out.strip() or "清理完成"]

    def run_reflog_expire(self, path: str) -> list[str]:
        """执行 Reflog 过期清理

        Args:
            path: 仓库路径

        Returns:
            执行输出
        """
        code, out, err = self._exec("git_reflog_expire", path=path, timeout=600)
        return [out.strip() or "Reflog 清理完成"]

    def run_delete(self, path: str) -> list[str]:
        """删除仓库

        Args:
            path: 仓库路径

        Returns:
            执行输出
        """
        code, out, err = self._exec("delete_directory", path=path)
        if code == 0:
            return [f"已删除: {path}"]
        return [f"删除失败: {err}"]

    def run_migrate(self, source: str, target: str) -> list[str]:
        """迁移仓库

        Args:
            source: 源路径
            target: 目标路径

        Returns:
            执行输出
        """
        code, out, err = self._exec("move_directory", path=source, target=target)
        if code == 0:
            return [f"已迁移: {source} -> {target}"]
        return [f"迁移失败: {err}"]

    def get_disk_usage(self, path: str = "/") -> Optional[str]:
        """获取磁盘使用情况

        Args:
            path: 路径

        Returns:
            磁盘使用信息
        """
        code, out, _ = self._exec("disk_usage", path=path)
        return out.strip() if out.strip() else None
