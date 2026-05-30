"""本地 Git 仓库扫描器 - 并发优化版"""

import os
import platform
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Callable, Optional

from ..models.schemas import RepoInfo, ScanProgress, TaskStatus, now_iso
from ..utils.disk import dir_size, get_all_drives

# Windows 平台下隐藏子进程窗口
_CREATION_FLAGS = subprocess.CREATE_NO_WINDOW if platform.system() == "Windows" else 0


# 跳过的目录列表（提高扫描速度）
SKIP_DIRS = {
    # 系统目录
    'Windows', 'Program Files', 'Program Files (x86)', 'ProgramData',
    '$Recycle.Bin', 'System Volume Information', 'Recovery',
    # Windows junction/symlink 目录（指向其他位置，避免重复扫描）
    'Documents and Settings',
    # 包管理器缓存
    'node_modules', '__pycache__', '.venv', 'venv', 'env',
    'vendor', '.npm', '.yarn', '.pnpm',
    # 版本控制
    '.git', '.svn', '.hg',
    # IDE
    '.idea', '.vscode', '.vs',
    # 构建产物
    'dist', 'build', 'target', 'out',
    # 临时文件
    '.cache', '.tmp', 'tmp', 'Temp',
    # 其他大目录
    'AppData', '.local', '.gradle', '.m2', '.cargo', '.rustup',
    '.conda', '.pyenv', '.nvm', '.sdkman',
}


class LocalRepoScanner:
    """本地 Git 仓库扫描器 - 支持并发扫描"""

    def __init__(self, on_progress: Optional[Callable[[ScanProgress], None]] = None):
        """初始化扫描器

        Args:
            on_progress: 进度回调函数
        """
        self._on_progress = on_progress
        self._stop_event = threading.Event()
        self._progress = ScanProgress()
        self._lock = threading.Lock()
        self._found_repos: list[RepoInfo] = []

    def scan_drives(self, drives: list[str], max_depth: int = 5, max_workers: int = 4) -> list[RepoInfo]:
        """扫描指定驱动器（并发版）

        Args:
            drives: 驱动器列表，如 ["C", "D"] 或 ["/home"]
            max_depth: 最大扫描深度
            max_workers: 并发线程数

        Returns:
            发现的仓库列表
        """
        self._progress = ScanProgress(
            status=TaskStatus.RUNNING,
            drives_total=len(drives),
            started_at=now_iso(),
        )
        self._found_repos = []
        self._report_progress()

        # 构建根路径列表
        roots = []
        for drive in drives:
            if os.name == 'nt' and len(drive) == 1 and drive.isalpha():
                roots.append(f"{drive}:\\")
            else:
                roots.append(drive)

        # 并发扫描每个驱动器
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = {}
            for i, root in enumerate(roots):
                if self._stop_event.is_set():
                    break
                future = executor.submit(self._scan_single_drive, root, max_depth, i)
                futures[future] = root

            # 等待完成
            for future in as_completed(futures):
                if self._stop_event.is_set():
                    break
                try:
                    repos = future.result()
                    with self._lock:
                        self._found_repos.extend(repos)
                        self._progress.repos_found = len(self._found_repos)
                    self._report_progress()
                except Exception as e:
                    self._progress.error = str(e)

        self._progress.status = TaskStatus.SUCCESS
        self._progress.finished_at = now_iso()
        self._progress.drives_scanned = len(drives)
        self._report_progress()

        return self._found_repos

    def scan_directories(self, directories: list[str], max_depth: int = 5, max_workers: int = 4) -> list[RepoInfo]:
        """扫描指定目录（用于增量扫描）

        Args:
            directories: 目录列表
            max_depth: 最大扫描深度
            max_workers: 并发线程数

        Returns:
            发现的仓库列表
        """
        self._progress = ScanProgress(
            status=TaskStatus.RUNNING,
            drives_total=len(directories),
            started_at=now_iso(),
        )
        self._report_progress()

        all_repos = []
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = {}
            for i, directory in enumerate(directories):
                if self._stop_event.is_set():
                    break
                future = executor.submit(self._scan_single_drive, directory, max_depth, i)
                futures[future] = directory

            for future in as_completed(futures):
                if self._stop_event.is_set():
                    break
                try:
                    repos = future.result()
                    all_repos.extend(repos)
                    with self._lock:
                        self._progress.repos_found = len(all_repos)
                    self._report_progress()
                except Exception:
                    pass

        self._progress.status = TaskStatus.SUCCESS
        self._progress.finished_at = now_iso()
        self._report_progress()

        return all_repos

    def _scan_single_drive(self, root: str, max_depth: int, drive_index: int) -> list[RepoInfo]:
        """扫描单个驱动器/目录

        Args:
            root: 根目录
            max_depth: 最大深度
            drive_index: 驱动器索引

        Returns:
            仓库列表
        """
        repos = []
        root_depth = root.count(os.sep)
        seen_real_paths = set()  # 用于去重 junction/symlink 指向的目录

        with self._lock:
            self._progress.current_drive = root
            self._progress.drives_scanned = drive_index
        self._report_progress()

        try:
            for dirpath, dirnames, filenames in os.walk(root, topdown=True):
                if self._stop_event.is_set():
                    break

                # 深度控制
                current_depth = dirpath.count(os.sep) - root_depth
                if current_depth >= max_depth:
                    dirnames.clear()
                    continue

                # 去重：跳过已通过 junction/symlink 访问过的真实路径
                real_path = os.path.realpath(dirpath)
                if real_path in seen_real_paths:
                    dirnames.clear()
                    continue
                seen_real_paths.add(real_path)

                # 更新当前扫描路径（只在浅层更新，减少锁竞争）
                if current_depth <= 2:
                    with self._lock:
                        self._progress.current_path = dirpath
                    self._report_progress()

                # 先检测 .git 目录（在过滤之前，否则以 . 开头的会被跳过）
                if '.git' in dirnames:
                    git_dir = os.path.join(dirpath, '.git')
                    repo = self._analyze_repo(dirpath, git_dir)
                    if repo:
                        repo.repo_type = self._classify_repo(dirpath)
                        repos.append(repo)
                        with self._lock:
                            self._progress.repos_found += 1
                        self._report_progress()
                    # 不递归进入 .git 目录
                    dirnames.remove('.git')

                # 跳过已知非项目目录（同时检查 junction/symlink 解析后的真实名称）
                if current_depth > 0:
                    def _should_skip(d):
                        if d.startswith('.'):
                            return True
                        if d in SKIP_DIRS:
                            return True
                        # 检查 junction/symlink 解析后的真实名称
                        try:
                            real_name = os.path.basename(os.path.realpath(os.path.join(dirpath, d)))
                            if real_name in SKIP_DIRS:
                                return True
                        except Exception:
                            pass
                        return False
                    dirnames[:] = [d for d in dirnames if not _should_skip(d)]

        except PermissionError:
            pass
        except Exception as e:
            with self._lock:
                self._progress.error = str(e)

        return repos

    def _analyze_repo(self, repo_path: str, git_dir: str) -> Optional[RepoInfo]:
        """分析仓库信息

        Args:
            repo_path: 仓库根目录
            git_dir: .git 目录路径

        Returns:
            仓库信息，失败返回 None
        """
        try:
            # 解析 junction/symlink 到真实路径
            repo_path = os.path.realpath(repo_path)
            git_dir = os.path.realpath(git_dir)
            path_hash = RepoInfo.generate_hash(repo_path)
            name = os.path.basename(repo_path)

            # 计算大小
            total_size = dir_size(git_dir)

            # 获取 Git 信息（并发执行多个命令）
            git_info = self._get_git_info_parallel(repo_path)

            cc = git_info.get('commit_count', 0)
            bc = git_info.get('branch_count', 0)
            is_empty = (cc == 0 and bc == 0)

            return RepoInfo(
                path=repo_path,
                path_hash=path_hash,
                name=name,
                commit_count=cc,
                branch_count=bc,
                total_size_bytes=total_size,
                current_branch=git_info.get('current_branch', 'HEAD'),
                last_commit_date=git_info.get('last_date'),
                last_commit_message=git_info.get('last_message'),
                last_commit_author=git_info.get('last_author'),
                remote_url=git_info.get('remote_url'),
                is_empty=is_empty,
            )
        except Exception:
            return None

    @staticmethod
    def _classify_repo(path: str) -> str:
        """判断仓库类型

        Args:
            path: 仓库路径

        Returns:
            "home" 或 "project"
        """
        from pathlib import Path
        try:
            home = Path.home().resolve()
            repo = Path(path).resolve()
            if repo == home:
                return "home"
        except Exception:
            pass
        return "project"

    def _get_git_info_parallel(self, repo_path: str) -> dict:
        """并发获取 Git 信息

        Args:
            repo_path: 仓库路径

        Returns:
            Git 信息字典
        """
        info = {}
        commands = {
            'commit_count': ['git', '-C', repo_path, 'rev-list', '--count', 'HEAD'],
            'current_branch': ['git', '-C', repo_path, 'branch', '--show-current'],
            'branch_output': ['git', '-C', repo_path, 'branch', '-a'],
            'last_commit': ['git', '-C', repo_path, 'log', '-1', '--format=%aI|%s|%an'],
            'remote_url': ['git', '-C', repo_path, 'remote', 'get-url', 'origin'],
        }

        results = {}
        with ThreadPoolExecutor(max_workers=5) as executor:
            futures = {executor.submit(self._run_git_cmd, cmd): key for key, cmd in commands.items()}
            for future in as_completed(futures):
                key = futures[future]
                try:
                    results[key] = future.result()
                except Exception:
                    results[key] = ''

        # 解析结果
        cc = results.get('commit_count', '')
        info['commit_count'] = int(cc) if cc.isdigit() else 0

        branch_output = results.get('branch_output', '')
        info['branch_count'] = len(branch_output.splitlines()) if branch_output else 0

        info['current_branch'] = results.get('current_branch', '').strip() or 'HEAD'

        last_commit = results.get('last_commit', '')
        if last_commit and '|' in last_commit:
            parts = last_commit.split('|', 2)
            info['last_date'] = parts[0]
            info['last_message'] = parts[1] if len(parts) > 1 else ''
            info['last_author'] = parts[2] if len(parts) > 2 else ''

        remote_url = results.get('remote_url', '').strip()
        info['remote_url'] = remote_url if remote_url else None

        return info

    @staticmethod
    def _run_git_cmd(cmd: list[str]) -> str:
        """执行 Git 命令

        Args:
            cmd: 命令列表

        Returns:
            命令输出
        """
        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=10,
                encoding='utf-8',
                errors='replace',
                creationflags=_CREATION_FLAGS,
            )
            return result.stdout.strip()
        except Exception:
            return ''

    def stop(self) -> None:
        """停止扫描"""
        self._stop_event.set()

    def _report_progress(self) -> None:
        """报告进度"""
        if self._on_progress:
            self._on_progress(self._progress)

    @property
    def progress(self) -> ScanProgress:
        """获取当前进度"""
        return self._progress


def get_available_drives() -> list[dict]:
    """获取可用驱动器信息

    Returns:
        驱动器信息列表
    """
    from ..utils.disk import get_drive_info
    return get_drive_info()


def auto_detect_drives() -> list[str]:
    """自动检测可用驱动器

    Returns:
        驱动器字母列表
    """
    return get_all_drives()
