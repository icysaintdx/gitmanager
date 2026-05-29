"""本地 Git 命令执行器"""

import os
import platform
import shutil
import subprocess
from typing import Optional

from ..models.schemas import CommitInfo, BranchInfo, SizeBreakdown
from ..utils.disk import dir_size

# Windows 平台下隐藏子进程窗口
_CREATION_FLAGS = subprocess.CREATE_NO_WINDOW if platform.system() == "Windows" else 0


class LocalGitExecutor:
    """本地 Git 命令执行器"""

    def __init__(self):
        """初始化执行器"""
        self._timeout = 300  # 默认超时 5 分钟

    def run_gc(self, repo_path: str) -> list[str]:
        """执行 Git GC 压缩

        Args:
            repo_path: 仓库路径

        Returns:
            执行输出
        """
        output = []
        steps = [
            (["git", "-C", repo_path, "reflog", "expire", "--expire=now", "--all"], "Reflog 过期清理"),
            (["git", "-C", repo_path, "gc", "--aggressive", "--prune=now"], "GC 压缩"),
            (["git", "-C", repo_path, "remote", "prune", "origin"], "远程引用清理"),
        ]
        for cmd, label in steps:
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=self._timeout,
                encoding='utf-8',
                errors='replace',
                creationflags=_CREATION_FLAGS,
            )
            line = f"[{label}] {'成功' if result.returncode == 0 else result.stderr.strip()}"
            output.append(line)
        return output

    def run_clean(self, repo_path: str) -> list[str]:
        """执行 Git Clean 清理

        Args:
            repo_path: 仓库路径

        Returns:
            执行输出
        """
        output = []
        steps = [
            (["git", "-C", repo_path, "clean", "-fd"], "清理未跟踪文件"),
            (["git", "-C", repo_path, "remote", "prune", "origin"], "清理远程引用"),
        ]
        for cmd, label in steps:
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=120,
                encoding='utf-8',
                errors='replace',
            creationflags=_CREATION_FLAGS,
            )
            out = result.stdout.strip() or "成功"
            output.append(f"[{label}] {out}")
        return output

    def run_delete(self, repo_path: str) -> list[str]:
        """删除仓库

        Args:
            repo_path: 仓库路径

        Returns:
            执行输出
        """
        if not os.path.exists(repo_path):
            return [f"错误: 路径不存在 {repo_path}"]

        shutil.rmtree(repo_path)
        return [f"已删除: {repo_path}"]

    def run_migrate(self, source: str, target: str) -> list[str]:
        """迁移仓库

        Args:
            source: 源路径
            target: 目标路径

        Returns:
            执行输出
        """
        if not os.path.exists(source):
            return [f"错误: 源路径不存在 {source}"]

        # 确保目标目录存在
        target_parent = os.path.dirname(target)
        if not os.path.exists(target_parent):
            os.makedirs(target_parent, exist_ok=True)

        shutil.move(source, target)
        return [f"已迁移: {source} -> {target}"]

    def get_commits(self, repo_path: str, limit: int = 100, offset: int = 0) -> list[CommitInfo]:
        """获取提交历史

        Args:
            repo_path: 仓库路径
            limit: 返回数量限制
            offset: 偏移量

        Returns:
            提交信息列表
        """
        cmd = [
            "git", "-C", repo_path, "log",
            f"--skip={offset}",
            f"-n {limit}" if limit > 0 else "",
            "--pretty=format:%H|%h|%an|%ae|%aI|%s",
        ]
        cmd = [c for c in cmd if c]  # 移除空字符串
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=30,
            encoding='utf-8',
            errors='replace',
            creationflags=_CREATION_FLAGS,
        )

        commits = []
        for line in result.stdout.splitlines():
            parts = line.split("|", 5)
            if len(parts) >= 6:
                commits.append(CommitInfo(
                    hash=parts[0],
                    short_hash=parts[1],
                    author=parts[2],
                    author_email=parts[3],
                    date=parts[4],
                    message=parts[5],
                ))
        return commits

    def get_branches(self, repo_path: str) -> list[BranchInfo]:
        """获取分支列表

        Args:
            repo_path: 仓库路径

        Returns:
            分支信息列表
        """
        cmd = [
            "git", "-C", repo_path, "for-each-ref",
            "--format=%(refname:short)|%(objectname:short)|%(authordate:iso)|%(subject)|%(HEAD)",
            "refs/heads/", "refs/remotes/",
        ]
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=30,
            encoding='utf-8',
            errors='replace',
            creationflags=_CREATION_FLAGS,
        )

        # 获取当前分支
        current_branch = self._git_cmd(repo_path, ["branch", "--show-current"]).strip()

        branches = []
        for line in result.stdout.splitlines():
            parts = line.split("|", 4)
            if len(parts) >= 4:
                name = parts[0]
                is_remote = name.startswith("origin/") or name.startswith("remotes/")
                is_current = (not is_remote) and (name == current_branch)

                branches.append(BranchInfo(
                    name=name,
                    is_current=is_current,
                    is_remote=is_remote,
                    last_commit_hash=parts[1],
                    last_commit_date=parts[2],
                    last_commit_message=parts[3],
                ))
        return branches

    def get_commit_detail(self, repo_path: str, commit_hash: str) -> Optional[dict]:
        """获取提交详情（包含修改的文件列表）

        Args:
            repo_path: 仓库路径
            commit_hash: 提交哈希

        Returns:
            提交详情字典，包含 files_changed 等信息
        """
        import subprocess

        # 获取提交基本信息
        info_cmd = [
            "git", "-C", repo_path, "log", "-1",
            "--pretty=format:%H|%h|%an|%ae|%aI|%s|%P",
            commit_hash,
        ]
        info_result = subprocess.run(
            info_cmd, capture_output=True, text=True,
            timeout=30, encoding='utf-8', errors='replace',
            creationflags=_CREATION_FLAGS,
        )
        if info_result.returncode != 0:
            return None

        parts = info_result.stdout.strip().split("|", 6)
        if len(parts) < 7:
            return None

        # 获取修改的文件列表
        files_cmd = [
            "git", "-C", repo_path, "diff-tree",
            "--no-commit-id", "-r", "--name-status", commit_hash,
        ]
        files_result = subprocess.run(
            files_cmd, capture_output=True, text=True,
            timeout=30, encoding='utf-8', errors='replace',
            creationflags=_CREATION_FLAGS,
        )

        files_changed = []
        for line in files_result.stdout.splitlines():
            if line.strip():
                parts_f = line.split("\t", 1)
                if len(parts_f) == 2:
                    status_map = {"A": "新增", "M": "修改", "D": "删除", "R": "重命名"}
                    files_changed.append({
                        "status": status_map.get(parts_f[0].strip()[0], parts_f[0].strip()),
                        "path": parts_f[1].strip(),
                    })

        # 获取 .git 目录位置
        git_dir_cmd = ["git", "-C", repo_path, "rev-parse", "--git-dir"]
        git_dir_result = subprocess.run(
            git_dir_cmd, capture_output=True, text=True,
            timeout=10, encoding='utf-8', errors='replace',
            creationflags=_CREATION_FLAGS,
        )
        git_dir = git_dir_result.stdout.strip() if git_dir_result.returncode == 0 else ".git"

        # 获取统计信息
        stat_cmd = [
            "git", "-C", repo_path, "diff-tree",
            "--no-commit-id", "--stat", commit_hash,
        ]
        stat_result = subprocess.run(
            stat_cmd, capture_output=True, text=True,
            timeout=30, encoding='utf-8', errors='replace',
            creationflags=_CREATION_FLAGS,
        )

        return {
            "hash": parts[0],
            "short_hash": parts[1],
            "author": parts[2],
            "author_email": parts[3],
            "date": parts[4],
            "message": parts[5],
            "parents": parts[6].split() if parts[6] else [],
            "files_changed": files_changed,
            "files_count": len(files_changed),
            "git_dir": git_dir,
            "stat": stat_result.stdout.strip() if stat_result.returncode == 0 else "",
        }

    def delete_commit(self, repo_path: str, commit_hash: str) -> dict:
        """删除指定提交（使用 rebase）

        Args:
            repo_path: 仓库路径
            commit_hash: 提交哈希

        Returns:
            操作结果
        """
        import subprocess

        # 检查是否有未提交的更改
        status_cmd = ["git", "-C", repo_path, "status", "--porcelain"]
        status_result = subprocess.run(
            status_cmd, capture_output=True, text=True,
            timeout=10, encoding='utf-8', errors='replace',
            creationflags=_CREATION_FLAGS,
        )
        if status_result.stdout.strip():
            return {"error": "有未提交的更改，请先提交或暂存"}

        # 获取提交的父提交
        parent_cmd = [
            "git", "-C", repo_path, "rev-parse", f"{commit_hash}^",
        ]
        parent_result = subprocess.run(
            parent_cmd, capture_output=True, text=True,
            timeout=10, encoding='utf-8', errors='replace',
            creationflags=_CREATION_FLAGS,
        )
        if parent_result.returncode != 0:
            return {"error": "无法获取父提交"}

        parent_hash = parent_result.stdout.strip()

        # 使用 rebase 删除提交
        rebase_cmd = [
            "git", "-C", repo_path, "rebase",
            "--onto", parent_hash, commit_hash, "HEAD",
        ]
        rebase_result = subprocess.run(
            rebase_cmd, capture_output=True, text=True,
            timeout=60, encoding='utf-8', errors='replace',
            creationflags=_CREATION_FLAGS,
        )

        if rebase_result.returncode != 0:
            # 回滚 rebase
            subprocess.run(
                ["git", "-C", repo_path, "rebase", "--abort"],
                capture_output=True, text=True,
                timeout=10, encoding='utf-8', errors='replace',
            creationflags=_CREATION_FLAGS,
            )
            return {"error": f"删除失败: {rebase_result.stderr.strip()}"}

        return {"message": f"已删除提交 {commit_hash[:7]}", "output": rebase_result.stdout.strip()}

    def revert_commit(self, repo_path: str, commit_hash: str) -> dict:
        """撤销指定提交（创建新提交来反转更改）

        Args:
            repo_path: 仓库路径
            commit_hash: 提交哈希

        Returns:
            操作结果
        """
        import subprocess

        cmd = [
            "git", "-C", repo_path, "revert",
            "--no-edit", commit_hash,
        ]
        result = subprocess.run(
            cmd, capture_output=True, text=True,
            timeout=60, encoding='utf-8', errors='replace',
            creationflags=_CREATION_FLAGS,
        )

        if result.returncode != 0:
            # 回滚 revert
            subprocess.run(
                ["git", "-C", repo_path, "revert", "--abort"],
                capture_output=True, text=True,
                timeout=10, encoding='utf-8', errors='replace',
            creationflags=_CREATION_FLAGS,
            )
            return {"error": f"撤销失败: {result.stderr.strip()}"}

        return {"message": f"已撤销提交 {commit_hash[:7]}", "output": result.stdout.strip()}

    def get_size_breakdown(self, repo_path: str) -> SizeBreakdown:
        """获取空间占用明细

        Args:
            repo_path: 仓库路径

        Returns:
            空间占用明细
        """
        git_dir = os.path.join(repo_path, ".git")
        if not os.path.exists(git_dir):
            return SizeBreakdown()

        # 计算各目录大小
        objects_dir = os.path.join(git_dir, "objects")
        pack_dir = os.path.join(objects_dir, "pack")
        refs_dir = os.path.join(git_dir, "refs")
        logs_dir = os.path.join(git_dir, "logs")
        hooks_dir = os.path.join(git_dir, "hooks")

        total = dir_size(git_dir)
        objects = dir_size(objects_dir) if os.path.exists(objects_dir) else 0
        pack = dir_size(pack_dir) if os.path.exists(pack_dir) else 0
        refs = dir_size(refs_dir) if os.path.exists(refs_dir) else 0
        logs = dir_size(logs_dir) if os.path.exists(logs_dir) else 0
        hooks = dir_size(hooks_dir) if os.path.exists(hooks_dir) else 0
        other = total - objects - refs - logs - hooks

        # 统计 pack 文件数量
        packfile_count = 0
        if os.path.exists(pack_dir):
            packfile_count = len([f for f in os.listdir(pack_dir) if f.endswith('.pack')])

        # 统计 loose objects 数量
        loose_count = 0
        if os.path.exists(objects_dir):
            for d in os.listdir(objects_dir):
                if len(d) == 2 and d.isalnum():  # Git objects 目录格式
                    d_path = os.path.join(objects_dir, d)
                    if os.path.isdir(d_path):
                        loose_count += len(os.listdir(d_path))

        return SizeBreakdown(
            total_bytes=total,
            objects_bytes=objects,
            pack_bytes=pack,
            refs_bytes=refs,
            logs_bytes=logs,
            hooks_bytes=hooks,
            other_bytes=max(0, other),
            packfile_count=packfile_count,
            loose_object_count=loose_count,
        )

    def get_timeline(self, repo_path: str, days: int = 90) -> list[dict]:
        """获取提交时间线

        Args:
            repo_path: 仓库路径
            days: 天数

        Returns:
            时间线数据列表
        """
        from datetime import datetime, timedelta

        # 计算起始日期
        since = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")

        cmd = [
            "git", "-C", repo_path, "log",
            f"--since={since}",
            "--pretty=format:%aI",
            "--no-merges",
        ]
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=60,
            encoding='utf-8',
            errors='replace',
            creationflags=_CREATION_FLAGS,
        )

        # 按日期统计
        date_counts = {}
        for line in result.stdout.splitlines():
            if line:
                date = line[:10]  # YYYY-MM-DD
                date_counts[date] = date_counts.get(date, 0) + 1

        # 填充缺失日期
        timeline = []
        current = datetime.strptime(since, "%Y-%m-%d")
        end = datetime.now()

        while current <= end:
            date_str = current.strftime("%Y-%m-%d")
            timeline.append({
                "date": date_str,
                "commit_count": date_counts.get(date_str, 0),
            })
            current += timedelta(days=1)

        return timeline

    @staticmethod
    def _git_cmd(repo_path: str, args: list[str]) -> str:
        """执行 Git 命令

        Args:
            repo_path: 仓库路径
            args: 命令参数

        Returns:
            命令输出
        """
        try:
            result = subprocess.run(
                ["git", "-C", repo_path] + args,
                capture_output=True,
                text=True,
                timeout=10,
                encoding='utf-8',
                errors='replace',
            creationflags=_CREATION_FLAGS,
            )
            return result.stdout.strip()
        except Exception:
            return ""
