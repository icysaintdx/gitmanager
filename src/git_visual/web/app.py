"""FastAPI Web UI - Git 仓库可视化管理 v2.0"""

from __future__ import annotations

import json
import os
import threading
from datetime import datetime
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Query, UploadFile, File
from fastapi.responses import HTMLResponse, FileResponse
from fastapi.middleware.cors import CORSMiddleware

from ..models.schemas import (
    RepoInfo, CommitInfo, BranchInfo, ScanProgress, TaskStatus,
    SSHConfig, SSHSession, ManagementTask, SystemSummary,
    RepoBackup, ProjectDetails, now_iso, generate_task_id,
)
from ..scanner.local import LocalRepoScanner, auto_detect_drives
from ..scanner.project import ProjectAnalyzer
from ..executor.local import LocalGitExecutor
from ..executor.remote import RemoteGitExecutor
from ..ssh.connection import SSHConnectionManager
from ..ssh.adaptive import get_system_info
from ..utils.disk import get_drive_info, format_bytes
from ..storage.index import RepoIndex


# --- 全局状态 ---

class RuntimeState:
    """运行时状态管理"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.scan = ScanProgress()
        self.repos: dict[str, RepoInfo] = {}
        self.tasks: dict[str, ManagementTask] = {}
        self.ssh_sessions: dict[str, SSHSession] = {}
        self.ssh_scan_results: dict[str, dict[str, dict]] = {}  # session_id -> {path_hash -> repo_info}
        self.ssh_logs: dict[str, list[str]] = {}  # session_id -> log lines
        self.project_details: dict[str, ProjectDetails] = {}  # path_hash -> ProjectDetails

    def add_repo(self, repo: RepoInfo) -> None:
        with self._lock:
            self.repos[repo.path_hash] = repo

    def get_repo(self, path_hash: str) -> Optional[RepoInfo]:
        with self._lock:
            return self.repos.get(path_hash)

    def list_repos(self, sort_by: str = "size", page: int = 1, page_size: int = 50, hide_empty: bool = True) -> tuple[list[RepoInfo], int]:
        with self._lock:
            repos = list(self.repos.values())

        if hide_empty:
            repos = [r for r in repos if not getattr(r, "is_empty", False)]

        if sort_by == "size":
            repos.sort(key=lambda r: r.total_size_bytes, reverse=True)
        elif sort_by == "commits":
            repos.sort(key=lambda r: r.commit_count, reverse=True)
        elif sort_by == "name":
            repos.sort(key=lambda r: r.name.lower())
        elif sort_by == "date":
            repos.sort(key=lambda r: r.last_commit_date or "", reverse=True)

        total = len(repos)
        start = (page - 1) * page_size
        end = start + page_size
        return repos[start:end], total

    def add_task(self, task: ManagementTask) -> None:
        with self._lock:
            self.tasks[task.task_id] = task

    def get_task(self, task_id: str) -> Optional[ManagementTask]:
        with self._lock:
            return self.tasks.get(task_id)

    def update_scan(self, progress: ScanProgress) -> None:
        with self._lock:
            self.scan = progress

    def set_project_details(self, path_hash: str, details: ProjectDetails) -> None:
        with self._lock:
            self.project_details[path_hash] = details

    def get_project_details(self, path_hash: str) -> Optional[ProjectDetails]:
        with self._lock:
            return self.project_details.get(path_hash)


STATE = RuntimeState()
SSH_MGR = SSHConnectionManager()
_SCAN_THREAD: Optional[threading.Thread] = None

# 备份文件路径
BACKUP_DIR = Path.home() / ".git-visual-manager"
BACKUP_FILE = BACKUP_DIR / "repos_backup.json"
SSH_SERVERS_FILE = BACKUP_DIR / "ssh_servers.json"
CONFIG_FILE = BACKUP_DIR / "config.json"
INDEX_DB_FILE = BACKUP_DIR / "index.db"


def _load_config() -> dict:
    """加载配置（索引模式等），失败返回默认值"""
    try:
        if CONFIG_FILE.exists():
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return {"index_mode": "standard"}


def _save_config(cfg: dict) -> None:
    """保存配置"""
    try:
        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


# SQLite 索引（标准 / 可选 FTS5，默认标准）
_CONFIG = _load_config()
INDEX = RepoIndex(INDEX_DB_FILE, mode=_CONFIG.get("index_mode", "standard"))


def create_app() -> FastAPI:
    app = FastAPI(
        title="Git Visual Manager",
        description="Git 仓库可视化管理工具 v2.0",
        version="2.0.0",
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.on_event("startup")
    async def startup_event():
        """启动时初始化索引并自动加载备份"""
        try:
            INDEX.init_db()
        except Exception as e:
            print(f"索引初始化失败: {e}")
        _load_backup_on_startup()

    # --- 前端页面 ---
    @app.get("/", response_class=HTMLResponse)
    async def index() -> str:
        return _HTML_PAGE

    # --- 驱动器检测 ---
    @app.get("/api/drives")
    async def get_drives() -> dict:
        """获取可用驱动器"""
        drives = get_drive_info()
        return {"drives": drives}

    # --- 扫描端点 ---
    @app.get("/api/scan/start")
    async def start_scan(
        drives: str = Query("", description="驱动器列表，逗号分隔，为空则自动检测"),
        depth: int = Query(5, description="扫描深度"),
        workers: int = Query(4, description="并发线程数"),
    ) -> dict:
        """开始扫描"""
        # 仅当后台线程仍存活时拒绝重复扫描；否则允许重启（避免状态卡在 RUNNING）
        global _SCAN_THREAD
        if _SCAN_THREAD is not None and _SCAN_THREAD.is_alive():
            raise HTTPException(400, "扫描正在进行中")

        # 自动检测驱动器
        if not drives:
            drive_list = auto_detect_drives()
        else:
            drive_list = [d.strip() for d in drives.split(",") if d.strip()]

        if not drive_list:
            raise HTTPException(400, "未找到可用驱动器")

        def _scan_thread():
            scanner = LocalRepoScanner(on_progress=STATE.update_scan)
            try:
                # 扫描到临时列表，完成后再原子替换，避免清空后扫描中断导致仓库丢失
                repos = scanner.scan_drives(drive_list, max_depth=depth, max_workers=workers)
                new_repos = {repo.path_hash: repo for repo in repos}
                with STATE._lock:
                    STATE.repos = new_repos
                # 自动备份
                _auto_backup()
                # 写入 SQLite 索引（失败不阻断扫描）
                try:
                    INDEX.replace_all(repos)
                except Exception as e:
                    print(f"索引写入失败: {e}")
            except Exception as e:
                STATE.update_scan(ScanProgress(
                    status=TaskStatus.ERROR,
                    error=str(e),
                    finished_at=now_iso(),
                ))

        _SCAN_THREAD = threading.Thread(target=_scan_thread, daemon=True)
        _SCAN_THREAD.start()

        return {"message": "扫描已开始", "drives": drive_list, "depth": depth, "workers": workers}

    @app.get("/api/scan/incremental")
    async def incremental_scan(
        directories: str = Query(..., description="目录列表，逗号分隔"),
        depth: int = Query(5, description="扫描深度"),
    ) -> dict:
        """增量扫描指定目录"""
        if STATE.scan.status == TaskStatus.RUNNING:
            raise HTTPException(400, "扫描正在进行中")

        dir_list = [d.strip() for d in directories.split(",") if d.strip()]
        if not dir_list:
            raise HTTPException(400, "未指定目录")

        def _scan_thread():
            scanner = LocalRepoScanner(on_progress=STATE.update_scan)
            try:
                repos = scanner.scan_directories(dir_list, max_depth=depth)
                for repo in repos:
                    STATE.add_repo(repo)
                _auto_backup()
                # 增量更新索引（逐个 upsert，失败不阻断）
                try:
                    for repo in repos:
                        INDEX.upsert(repo)
                except Exception as e:
                    print(f"索引更新失败: {e}")
            except Exception as e:
                STATE.update_scan(ScanProgress(
                    status=TaskStatus.ERROR,
                    error=str(e),
                    finished_at=now_iso(),
                ))

        thread = threading.Thread(target=_scan_thread, daemon=True)
        thread.start()

        return {"message": "增量扫描已开始", "directories": dir_list}

    @app.get("/api/scan/status")
    async def scan_status() -> dict:
        return STATE.scan.to_dict()

    @app.post("/api/scan/stop")
    async def stop_scan() -> dict:
        return {"message": "停止扫描请求已发送"}

    # --- 仓库端点 ---
    @app.get("/api/repos")
    async def list_repos(
        page: int = Query(1, ge=1),
        page_size: int = Query(50, ge=1, le=200),
        sort_by: str = Query("size", regex="^(size|commits|name|date)$"),
        hide_empty: bool = Query(True),
        q: str = Query(""),
    ) -> dict:
        # 优先走 SQLite 索引（服务端搜索/筛选/排序/分页）
        try:
            if not INDEX.is_empty_db():
                offset = (page - 1) * page_size
                rows, total = INDEX.query(
                    sort_by=sort_by, hide_empty=hide_empty, q=q.strip(),
                    limit=page_size, offset=offset,
                )
                return {"repos": rows, "total": total, "page": page, "page_size": page_size}
        except Exception as e:
            print(f"索引查询失败，回退内存: {e}")

        # 回退到内存查询
        repos, total = STATE.list_repos(sort_by=sort_by, page=page, page_size=page_size, hide_empty=hide_empty)
        result = [r.to_dict() for r in repos]
        if q.strip():
            ql = q.strip().lower()
            result = [r for r in result if ql in (r.get("name") or "").lower() or ql in (r.get("path") or "").lower()]
            total = len(result)
        return {
            "repos": result,
            "total": total,
            "page": page,
            "page_size": page_size,
        }

    @app.get("/api/config")
    async def get_config() -> dict:
        """读取配置（索引模式等）"""
        cfg = _load_config()
        return {"index_mode": cfg.get("index_mode", "standard")}

    @app.post("/api/config")
    async def set_config(payload: dict) -> dict:
        """更新配置；切换索引模式时重建 FTS"""
        cfg = _load_config()
        mode = payload.get("index_mode")
        if mode in ("standard", "fts5"):
            if mode != cfg.get("index_mode"):
                try:
                    INDEX.set_mode(mode)
                except Exception as e:
                    raise HTTPException(500, f"切换索引模式失败: {e}")
            cfg["index_mode"] = mode
            _save_config(cfg)
        return {"message": "已更新", "index_mode": cfg.get("index_mode", "standard")}

    @app.get("/api/repos/{path_hash}")
    async def get_repo(path_hash: str) -> dict:
        repo = STATE.get_repo(path_hash)
        if not repo:
            raise HTTPException(404, "仓库不存在")
        return repo.to_dict()

    @app.get("/api/repos/{path_hash}/commits")
    async def get_commits(
        path_hash: str,
        limit: int = Query(0, ge=0),
        offset: int = Query(0, ge=0),
    ) -> dict:
        repo = STATE.get_repo(path_hash)
        if not repo:
            raise HTTPException(404, "仓库不存在")
        executor = LocalGitExecutor()
        commits = executor.get_commits(repo.path, limit=limit, offset=offset)
        return {"commits": [c.to_dict() for c in commits]}

    @app.get("/api/repos/{path_hash}/commits/{commit_hash}")
    async def get_commit_detail(path_hash: str, commit_hash: str) -> dict:
        """获取提交详情（包含修改的文件列表）"""
        repo = STATE.get_repo(path_hash)
        if not repo:
            raise HTTPException(404, "仓库不存在")
        executor = LocalGitExecutor()
        detail = executor.get_commit_detail(repo.path, commit_hash)
        if not detail:
            raise HTTPException(404, "提交不存在")
        return detail

    @app.post("/api/repos/{path_hash}/commits/{commit_hash}/delete")
    async def delete_commit(path_hash: str, commit_hash: str, confirm: bool = Query(False)) -> dict:
        """删除指定提交"""
        if not confirm:
            raise HTTPException(400, "需要确认删除")
        repo = STATE.get_repo(path_hash)
        if not repo:
            raise HTTPException(404, "仓库不存在")
        executor = LocalGitExecutor()
        result = executor.delete_commit(repo.path, commit_hash)
        if "error" in result:
            raise HTTPException(400, result["error"])
        return result

    @app.post("/api/repos/{path_hash}/commits/{commit_hash}/revert")
    async def revert_commit(path_hash: str, commit_hash: str) -> dict:
        """撤销指定提交"""
        repo = STATE.get_repo(path_hash)
        if not repo:
            raise HTTPException(404, "仓库不存在")
        executor = LocalGitExecutor()
        result = executor.revert_commit(repo.path, commit_hash)
        if "error" in result:
            raise HTTPException(400, result["error"])
        return result

    @app.get("/api/repos/{path_hash}/branches")
    async def get_branches(path_hash: str) -> dict:
        repo = STATE.get_repo(path_hash)
        if not repo:
            raise HTTPException(404, "仓库不存在")
        executor = LocalGitExecutor()
        branches = executor.get_branches(repo.path)
        return {"branches": [b.to_dict() for b in branches]}

    @app.get("/api/repos/{path_hash}/size")
    async def get_size_breakdown(path_hash: str) -> dict:
        repo = STATE.get_repo(path_hash)
        if not repo:
            raise HTTPException(404, "仓库不存在")
        executor = LocalGitExecutor()
        size = executor.get_size_breakdown(repo.path)
        return size.to_dict()

    @app.get("/api/repos/{path_hash}/timeline")
    async def get_timeline(
        path_hash: str,
        days: int = Query(90, ge=7, le=365),
    ) -> dict:
        repo = STATE.get_repo(path_hash)
        if not repo:
            raise HTTPException(404, "仓库不存在")
        executor = LocalGitExecutor()
        timeline = executor.get_timeline(repo.path, days=days)
        return {"timeline": timeline}

    @app.get("/api/repos/{path_hash}/details")
    async def get_project_details(path_hash: str, force: bool = Query(False)) -> dict:
        """获取项目详情"""
        repo = STATE.get_repo(path_hash)
        if not repo:
            raise HTTPException(404, "仓库不存在")

        # 检查缓存
        details = STATE.get_project_details(path_hash)
        if details and not force:
            return details.to_dict()

        # 分析项目
        analyzer = ProjectAnalyzer()
        details = analyzer.analyze(repo.path)
        STATE.set_project_details(path_hash, details)
        return details.to_dict()

    # --- 管理操作端点 ---
    @app.post("/api/repos/{path_hash}/gc")
    async def run_gc(path_hash: str) -> dict:
        repo = STATE.get_repo(path_hash)
        if not repo:
            raise HTTPException(404, "仓库不存在")

        task_id = generate_task_id()
        task = ManagementTask(
            task_id=task_id,
            repo_path_hash=path_hash,
            operation="gc",
            status=TaskStatus.RUNNING,
            started_at=now_iso(),
        )
        STATE.add_task(task)

        def _run():
            try:
                executor = LocalGitExecutor()
                output = executor.run_gc(repo.path)
                task.output = output
                task.status = TaskStatus.SUCCESS
            except Exception as e:
                task.status = TaskStatus.ERROR
                task.error = str(e)
            finally:
                task.finished_at = now_iso()

        thread = threading.Thread(target=_run, daemon=True)
        thread.start()
        return {"task_id": task_id, "message": "GC 任务已启动"}

    @app.post("/api/repos/{path_hash}/clean")
    async def run_clean(path_hash: str) -> dict:
        repo = STATE.get_repo(path_hash)
        if not repo:
            raise HTTPException(404, "仓库不存在")

        task_id = generate_task_id()
        task = ManagementTask(
            task_id=task_id,
            repo_path_hash=path_hash,
            operation="clean",
            status=TaskStatus.RUNNING,
            started_at=now_iso(),
        )
        STATE.add_task(task)

        def _run():
            try:
                executor = LocalGitExecutor()
                output = executor.run_clean(repo.path)
                task.output = output
                task.status = TaskStatus.SUCCESS
            except Exception as e:
                task.status = TaskStatus.ERROR
                task.error = str(e)
            finally:
                task.finished_at = now_iso()

        thread = threading.Thread(target=_run, daemon=True)
        thread.start()
        return {"task_id": task_id, "message": "清理任务已启动"}

    @app.post("/api/repos/{path_hash}/delete")
    async def run_delete(path_hash: str, confirm: bool = Query(False)) -> dict:
        if not confirm:
            raise HTTPException(400, "需要确认删除")

        repo = STATE.get_repo(path_hash)
        if not repo:
            raise HTTPException(404, "仓库不存在")

        task_id = generate_task_id()
        task = ManagementTask(
            task_id=task_id,
            repo_path_hash=path_hash,
            operation="delete",
            status=TaskStatus.RUNNING,
            started_at=now_iso(),
        )
        STATE.add_task(task)

        def _run():
            try:
                executor = LocalGitExecutor()
                output = executor.run_delete(repo.path)
                task.output = output
                task.status = TaskStatus.SUCCESS
                with STATE._lock:
                    STATE.repos.pop(path_hash, None)
                try:
                    INDEX.delete(path_hash)
                except Exception:
                    pass
            except Exception as e:
                task.status = TaskStatus.ERROR
                task.error = str(e)
            finally:
                task.finished_at = now_iso()

        thread = threading.Thread(target=_run, daemon=True)
        thread.start()
        return {"task_id": task_id, "message": "删除任务已启动"}

    @app.post("/api/repos/{path_hash}/migrate")
    async def run_migrate(path_hash: str, target: str = Query(...)) -> dict:
        repo = STATE.get_repo(path_hash)
        if not repo:
            raise HTTPException(404, "仓库不存在")

        task_id = generate_task_id()
        task = ManagementTask(
            task_id=task_id,
            repo_path_hash=path_hash,
            operation="migrate",
            status=TaskStatus.RUNNING,
            started_at=now_iso(),
            extra={"target_path": target},
        )
        STATE.add_task(task)

        def _run():
            try:
                executor = LocalGitExecutor()
                output = executor.run_migrate(repo.path, target)
                task.output = output
                task.status = TaskStatus.SUCCESS
            except Exception as e:
                task.status = TaskStatus.ERROR
                task.error = str(e)
            finally:
                task.finished_at = now_iso()

        thread = threading.Thread(target=_run, daemon=True)
        thread.start()
        return {"task_id": task_id, "message": "迁移任务已启动"}

    @app.get("/api/tasks/{task_id}")
    async def get_task(task_id: str) -> dict:
        task = STATE.get_task(task_id)
        if not task:
            raise HTTPException(404, "任务不存在")
        return task.to_dict()

    # --- 备份/加载端点 ---
    @app.post("/api/backup/save")
    async def save_backup() -> dict:
        """保存仓库列表备份"""
        with STATE._lock:
            repos_data = [r.to_dict() for r in STATE.repos.values()]

        backup = RepoBackup(
            created_at=now_iso(),
            repos=repos_data,
        )

        # 保存到文件
        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        with open(BACKUP_FILE, 'w', encoding='utf-8') as f:
            json.dump(backup.to_dict(), f, ensure_ascii=False, indent=2)

        return {"message": "备份已保存", "file": str(BACKUP_FILE), "count": len(repos_data)}

    @app.post("/api/backup/load")
    async def load_backup(refresh: bool = Query(False)) -> dict:
        """加载仓库列表备份"""
        if not BACKUP_FILE.exists():
            raise HTTPException(404, "备份文件不存在")

        with open(BACKUP_FILE, 'r', encoding='utf-8') as f:
            data = json.load(f)

        backup = RepoBackup.from_dict(data)

        # 加载仓库
        with STATE._lock:
            STATE.repos.clear()
            for repo_data in backup.repos:
                repo = _repo_from_dict(repo_data)
                STATE.repos[repo.path_hash] = repo

        # 同步索引
        try:
            INDEX.replace_all(list(STATE.repos.values()))
        except Exception as e:
            print(f"索引同步失败: {e}")

        # 如果需要刷新，重新扫描
        if refresh:
            def _refresh():
                scanner = LocalRepoScanner(on_progress=STATE.update_scan)
                paths = [r.path for r in STATE.repos.values()]
                for path in paths:
                    if os.path.exists(path):
                        repo = scanner._analyze_repo(path, os.path.join(path, '.git'))
                        if repo:
                            STATE.add_repo(repo)

            thread = threading.Thread(target=_refresh, daemon=True)
            thread.start()

        return {
            "message": "备份已加载",
            "count": len(backup.repos),
            "backup_date": backup.created_at,
            "refreshing": refresh,
        }

    @app.get("/api/backup/download")
    async def download_backup() -> dict:
        """下载备份文件"""
        if not BACKUP_FILE.exists():
            raise HTTPException(404, "备份文件不存在")
        return FileResponse(BACKUP_FILE, filename="git_repos_backup.json")

    @app.post("/api/backup/upload")
    async def upload_backup(file: UploadFile = File(...)) -> dict:
        """上传备份文件"""
        content = await file.read()
        data = json.loads(content.decode('utf-8'))

        backup = RepoBackup.from_dict(data)

        with STATE._lock:
            STATE.repos.clear()
            for repo_data in backup.repos:
                repo = _repo_from_dict(repo_data)
                STATE.repos[repo.path_hash] = repo

        # 同步索引
        try:
            INDEX.replace_all(list(STATE.repos.values()))
        except Exception as e:
            print(f"索引同步失败: {e}")

        return {"message": "备份已导入", "count": len(backup.repos)}

    # --- SSH 端点 ---
    @app.post("/api/ssh/connect")
    async def ssh_connect(config: SSHConfig) -> dict:
        try:
            with STATE._lock:
                sid_tmp = "connecting"
                if sid_tmp not in STATE.ssh_logs:
                    STATE.ssh_logs[sid_tmp] = []
                STATE.ssh_logs[sid_tmp].append(f"[{now_iso().split('T')[1][:8]}] 正在连接 {config.username}@{config.host}:{config.port} ...")
            session = SSH_MGR.connect(config)
            with STATE._lock:
                STATE.ssh_sessions[session.session_id] = session
                # 迁移连接日志到正式 session
                if sid_tmp in STATE.ssh_logs:
                    STATE.ssh_logs[session.session_id] = STATE.ssh_logs.pop(sid_tmp)
            # 获取远程系统信息
            client = SSH_MGR._get_client(session.session_id)
            sys_info = get_system_info(client)
            with STATE._lock:
                STATE.ssh_logs[session.session_id].append(f"[{now_iso().split('T')[1][:8]}] 已连接 {sys_info.get('hostname','')} ({sys_info.get('system_type','')})")
            result = session.to_dict()
            result["system_info"] = sys_info
            result["session_id"] = session.session_id
            return result
        except Exception as e:
            with STATE._lock:
                if "connecting" in STATE.ssh_logs:
                    STATE.ssh_logs["connecting"].append(f"[{now_iso().split('T')[1][:8]}] 连接失败: {str(e)}")
            msg = str(e)
            msg = str(e)
            if "No existing session" in msg:
                msg = "SSH 服务未响应，请确认目标机器已开启 SSH 服务且端口正确"
            elif "Error reading" in msg:
                msg = "SSH 协议握手失败，请确认目标机器运行的是标准 SSH 服务"
            elif "Authentication" in msg:
                msg = "认证失败，请检查用户名和密码"
            elif "Connection refused" in msg:
                msg = "连接被拒绝，请确认 SSH 端口正确且服务已启动"
            elif "timed out" in msg or "Timeout" in msg:
                msg = "连接超时，请检查网络或防火墙设置"
            raise HTTPException(400, f"连接失败: {msg}")

    @app.get("/api/ssh/sessions")
    async def ssh_sessions() -> dict:
        sessions = SSH_MGR.list_sessions()
        result = []
        for s in sessions:
            d = s.to_dict()
            # 附加系统信息（如果已缓存）
            try:
                client = SSH_MGR._get_client(s.session_id)
                d["system_info"] = get_system_info(client)
            except Exception:
                d["system_info"] = {}
            result.append(d)
        return {"sessions": result}

    @app.get("/api/ssh/sessions/{session_id}/info")
    async def ssh_session_info(session_id: str) -> dict:
        """获取已连接会话的系统信息"""
        session = SSH_MGR.get_session(session_id)
        if not session:
            raise HTTPException(404, "会话不存在")
        client = SSH_MGR._get_client(session_id)
        sys_info = get_system_info(client)
        return {"system_info": sys_info, "session_id": session_id}

    @app.delete("/api/ssh/sessions/{session_id}")
    async def ssh_disconnect(session_id: str) -> dict:
        success = SSH_MGR.disconnect(session_id)
        if not success:
            raise HTTPException(404, "会话不存在")
        with STATE._lock:
            STATE.ssh_sessions.pop(session_id, None)
            STATE.ssh_logs.pop(session_id, None)
            STATE.ssh_scan_results.pop(session_id, None)
        return {"message": "已断开连接"}

    @app.post("/api/ssh/sessions/{session_id}/scan")
    async def ssh_scan(
        session_id: str,
        search_path: str = Query("/"),
        max_depth: int = Query(4, ge=1, le=8),
    ) -> dict:
        session = SSH_MGR.get_session(session_id)
        if not session:
            raise HTTPException(404, "会话不存在")

        def _append_log(sid: str, msg: str):
            with STATE._lock:
                if sid not in STATE.ssh_logs:
                    STATE.ssh_logs[sid] = []
                STATE.ssh_logs[sid].append(f"[{now_iso().split('T')[1][:8]}] {msg}")

        try:
            _append_log(session_id, f"开始扫描 {search_path} (深度 {max_depth})")
            executor = RemoteGitExecutor(SSH_MGR, session_id)
            repos = executor.scan_repos(search_path, max_depth)
            _append_log(session_id, f"发现 {len(repos)} 个仓库，正在获取详情...")

            result = []
            scan_map = {}
            for repo_path in repos[:50]:
                try:
                    size = executor.get_repo_size(repo_path)
                    commit_count = executor.get_commit_count(repo_path)
                    current_branch = executor.get_current_branch(repo_path)
                    last_commit = executor.get_last_commit(repo_path)
                    remote_url = executor.get_remote_url(repo_path)

                    repo_info = RepoInfo(
                        path=repo_path,
                        path_hash=RepoInfo.generate_hash(repo_path),
                        name=repo_path.split("/")[-1].split("\\")[-1],
                        commit_count=commit_count,
                        total_size_bytes=size,
                        current_branch=current_branch,
                        last_commit_date=last_commit.get("date") if last_commit else None,
                        last_commit_message=last_commit.get("message") if last_commit else None,
                        last_commit_author=last_commit.get("author") if last_commit else None,
                        remote_url=remote_url,
                    )
                    result.append(repo_info.to_dict())
                    scan_map[repo_info.path_hash] = repo_info.to_dict()
                    scan_map[repo_info.path_hash]["_path"] = repo_path
                except Exception:
                    continue

            with STATE._lock:
                STATE.ssh_scan_results[session_id] = scan_map
            _append_log(session_id, f"扫描完成，共 {len(result)} 个仓库")
            return {"repos": result, "total_found": len(repos)}
        except Exception as e:
            _append_log(session_id, f"扫描失败: {str(e)}")
            raise HTTPException(500, f"扫描失败: {str(e)}")

    @app.get("/api/ssh/sessions/{session_id}/repos/{path_hash}/commits")
    async def ssh_repo_commits(session_id: str, path_hash: str, limit: int = Query(0), offset: int = Query(0)) -> dict:
        """获取远程仓库提交历史"""
        session = SSH_MGR.get_session(session_id)
        if not session:
            raise HTTPException(404, "会话不存在")
        with STATE._lock:
            repo_data = STATE.ssh_scan_results.get(session_id, {}).get(path_hash)
        if not repo_data:
            raise HTTPException(404, "仓库不存在，请先扫描")
        repo_path = repo_data["_path"]
        executor = RemoteGitExecutor(SSH_MGR, session_id)
        commits = executor.get_commit_log(repo_path, depth=limit, offset=offset)
        return {"commits": commits}

    @app.get("/api/ssh/sessions/{session_id}/repos/{path_hash}/branches")
    async def ssh_repo_branches(session_id: str, path_hash: str) -> dict:
        """获取远程仓库分支列表"""
        session = SSH_MGR.get_session(session_id)
        if not session:
            raise HTTPException(404, "会话不存在")
        with STATE._lock:
            repo_data = STATE.ssh_scan_results.get(session_id, {}).get(path_hash)
        if not repo_data:
            raise HTTPException(404, "仓库不存在，请先扫描")
        repo_path = repo_data["_path"]
        executor = RemoteGitExecutor(SSH_MGR, session_id)
        branches = executor.get_branches(repo_path)
        return {"branches": branches}

    @app.get("/api/ssh/sessions/{session_id}/repos/{path_hash}/size")
    async def ssh_repo_size(session_id: str, path_hash: str) -> dict:
        """获取远程仓库空间占用"""
        session = SSH_MGR.get_session(session_id)
        if not session:
            raise HTTPException(404, "会话不存在")
        with STATE._lock:
            repo_data = STATE.ssh_scan_results.get(session_id, {}).get(path_hash)
        if not repo_data:
            raise HTTPException(404, "仓库不存在，请先扫描")
        repo_path = repo_data["_path"]
        executor = RemoteGitExecutor(SSH_MGR, session_id)
        disk_raw = executor.get_disk_usage(repo_path)
        # 解析 du 输出
        total_bytes = 0
        parts_dict = {}
        for line in disk_raw.splitlines():
            parts = line.strip().split("\t")
            if len(parts) >= 2:
                try:
                    kb = int(parts[0])
                    path = parts[1]
                    if path == repo_path or path == ".":
                        total_bytes = kb * 1024
                except ValueError:
                    pass
        if total_bytes == 0:
            total_bytes = executor.get_repo_size(repo_path)
        return {
            "total_bytes": total_bytes,
            "objects_bytes": 0,
            "pack_bytes": 0,
            "refs_bytes": 0,
            "logs_bytes": 0,
            "raw": disk_raw,
        }

    @app.get("/api/ssh/sessions/{session_id}/logs")
    async def ssh_logs(session_id: str, since: int = Query(0)) -> dict:
        """获取 SSH 会话的命令日志"""
        with STATE._lock:
            logs = STATE.ssh_logs.get(session_id, [])
        return {"logs": logs[since:], "total": len(logs)}

    # --- SSH 服务器管理端点 ---
    def _load_ssh_servers() -> list[dict]:
        """加载已保存的 SSH 服务器配置"""
        if not SSH_SERVERS_FILE.exists():
            return []
        try:
            with open(SSH_SERVERS_FILE, "r", encoding="utf-8") as f:
                return json.load(f).get("servers", [])
        except Exception:
            return []

    def _save_ssh_servers(servers: list[dict]):
        """保存 SSH 服务器配置"""
        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        with open(SSH_SERVERS_FILE, "w", encoding="utf-8") as f:
            json.dump({"servers": servers}, f, ensure_ascii=False, indent=2)

    @app.get("/api/ssh/servers")
    async def list_ssh_servers() -> dict:
        """获取已保存的 SSH 服务器列表"""
        return {"servers": _load_ssh_servers()}

    @app.post("/api/ssh/servers")
    async def save_ssh_server(config: SSHConfig) -> dict:
        """保存一个 SSH 服务器配置"""
        servers = _load_ssh_servers()
        # 用 host+port+username 去重
        key = f"{config.host}:{config.port}:{config.username}"
        entry = {
            "name": f"{config.username}@{config.host}:{config.port}",
            "host": config.host,
            "port": config.port,
            "username": config.username,
            "password": config.password or "",
            "private_key_path": config.private_key_path or "",
            "private_key_passphrase": config.private_key_passphrase or "",
            "proxy_type": config.proxy_type or "",
            "proxy_host": config.proxy_host or "",
            "proxy_port": config.proxy_port or "",
            "proxy_username": config.proxy_username or "",
            "proxy_password": config.proxy_password or "",
            "jump_host": config.jump_host or "",
            "jump_port": config.jump_port or 22,
            "jump_username": config.jump_username or "",
            "jump_password": config.jump_password or "",
            "jump_private_key_path": config.jump_private_key_path or "",
        }
        servers = [s for s in servers if f"{s['host']}:{s['port']}:{s['username']}" != key]
        servers.append(entry)
        _save_ssh_servers(servers)
        return {"message": "已保存", "servers": servers}

    @app.delete("/api/ssh/servers/{name}")
    async def delete_ssh_server(name: str) -> dict:
        """删除一个已保存的 SSH 服务器配置"""
        servers = _load_ssh_servers()
        servers = [s for s in servers if s.get("name") != name]
        _save_ssh_servers(servers)
        return {"message": "已删除", "servers": servers}

    # --- 系统端点 ---
    @app.get("/api/system/disks")
    async def get_disks() -> dict:
        return {"disks": get_drive_info()}

    @app.get("/api/system/summary")
    async def get_summary() -> dict:
        with STATE._lock:
            repos = list(STATE.repos.values())

        total_size = sum(r.total_size_bytes for r in repos)
        total_commits = sum(r.commit_count for r in repos)
        total_branches = sum(r.branch_count for r in repos)

        largest_repo = None
        largest_size = 0
        if repos:
            largest = max(repos, key=lambda r: r.total_size_bytes)
            largest_repo = largest.name
            largest_size = largest.total_size_bytes

        summary = SystemSummary(
            total_repos=len(repos),
            total_size_bytes=total_size,
            total_commits=total_commits,
            total_branches=total_branches,
            largest_repo=largest_repo,
            largest_repo_size=largest_size,
        )
        return summary.to_dict()

    @app.get("/healthz")
    async def healthz() -> dict:
        return {"status": "ok", "version": "2.0.0"}

    return app


def _auto_backup() -> None:
    """自动备份"""
    try:
        with STATE._lock:
            repos_data = [r.to_dict() for r in STATE.repos.values()]

        backup = RepoBackup(
            created_at=now_iso(),
            repos=repos_data,
        )

        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        with open(BACKUP_FILE, 'w', encoding='utf-8') as f:
            json.dump(backup.to_dict(), f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def _repo_from_dict(repo_data: dict) -> RepoInfo:
    """从字典构造 RepoInfo"""
    return RepoInfo(
        path=repo_data['path'],
        path_hash=repo_data['path_hash'],
        name=repo_data['name'],
        commit_count=repo_data.get('commit_count', 0),
        branch_count=repo_data.get('branch_count', 0),
        total_size_bytes=repo_data.get('total_size_bytes', 0),
        current_branch=repo_data.get('current_branch', 'HEAD'),
        last_commit_date=repo_data.get('last_commit_date'),
        last_commit_message=repo_data.get('last_commit_message'),
        last_commit_author=repo_data.get('last_commit_author'),
        remote_url=repo_data.get('remote_url'),
        repo_type=repo_data.get('repo_type', 'project'),
        is_empty=repo_data.get('is_empty', False),
    )


def _load_backup_on_startup() -> None:
    """启动时加载仓库：优先 SQLite 索引，DB 为空时回退 JSON 并迁移入库"""
    # 1) 优先从索引加载
    try:
        if not INDEX.is_empty_db():
            rows = INDEX.load_all()
            with STATE._lock:
                for repo_data in rows:
                    repo = _repo_from_dict(repo_data)
                    STATE.repos[repo.path_hash] = repo
            print(f"已从索引加载 {len(rows)} 个仓库")
            return
    except Exception as e:
        print(f"索引加载失败，回退备份: {e}")

    # 2) 回退到 JSON 备份
    try:
        if not BACKUP_FILE.exists():
            return

        with open(BACKUP_FILE, 'r', encoding='utf-8') as f:
            data = json.load(f)

        backup = RepoBackup.from_dict(data)

        with STATE._lock:
            for repo_data in backup.repos:
                repo = _repo_from_dict(repo_data)
                STATE.repos[repo.path_hash] = repo

        print(f"已自动加载 {len(backup.repos)} 个仓库（备份日期: {backup.created_at}）")

        # 一次性迁移到索引
        try:
            INDEX.import_json(backup.repos)
            print("已将备份迁移至索引数据库")
        except Exception as e:
            print(f"备份迁移索引失败: {e}")
    except Exception as e:
        print(f"加载备份失败: {e}")


def run_web(
    host: str = "0.0.0.0",
    port: int = 8900,
    reload: bool = False,
    log_level: str = "info",
) -> int:
    import uvicorn

    print(f"""
╔══════════════════════════════════════════════════════════════╗
║                Git Visual Manager v2.0.0                     ║
╠══════════════════════════════════════════════════════════════╣
║  服务地址: http://{host}:{port}
║  API 文档: http://{host}:{port}/docs
╚══════════════════════════════════════════════════════════════╝
""")

    uvicorn.run(
        "git_visual.web.app:create_app",
        host=host,
        port=port,
        reload=reload,
        log_level=log_level,
        factory=True,
    )
    return 0


# --- 内嵌前端 HTML v2.0 ---

_HTML_PAGE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Git Visual Manager</title>
    <script src="https://cdn.jsdelivr.net/npm/chart.js@4"></script>
    <script src="https://cdn.jsdelivr.net/npm/marked@12/marked.min.js"></script>
    <script src="https://cdn.jsdelivr.net/npm/dompurify@3/dist/purify.min.js"></script>
    <style>
        :root {
            --bg-primary: #0f172a;
            --bg-secondary: #1e293b;
            --bg-card: #ffffff;
            --bg-hover: #334155;
            --text-primary: #f8fafc;
            --text-secondary: #94a3b8;
            --text-dark: #1e293b;
            --accent: #3b82f6;
            --accent-hover: #2563eb;
            --danger: #ef4444;
            --success: #22c55e;
            --warning: #f59e0b;
            --border: #334155;
            --sidebar-width: 300px;
            --header-height: 50px;
        }

        * { margin: 0; padding: 0; box-sizing: border-box; }

        body {
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', 'PingFang SC', sans-serif;
            background: var(--bg-primary);
            color: var(--text-primary);
            height: 100vh;
            overflow: hidden;
        }

        header {
            height: var(--header-height);
            background: var(--bg-secondary);
            border-bottom: 1px solid var(--border);
            display: flex;
            align-items: center;
            justify-content: space-between;
            padding: 0 15px;
        }

        header h1 { font-size: 18px; font-weight: 600; }
        header h1 span { color: var(--accent); }

        .header-actions { display: flex; gap: 8px; }

        .btn {
            padding: 6px 12px;
            border: none;
            border-radius: 6px;
            cursor: pointer;
            font-size: 13px;
            font-weight: 500;
            transition: all 0.2s;
        }

        .btn-primary { background: var(--accent); color: white; }
        .btn-primary:hover { background: var(--accent-hover); }
        .btn-danger { background: var(--danger); color: white; }
        .btn-success { background: var(--success); color: white; }
        .btn-warning { background: var(--warning); color: white; }
        .btn-outline { background: transparent; border: 1px solid var(--border); color: var(--text-primary); }
        .btn-outline:hover { background: var(--bg-hover); }
        .btn-sm { padding: 4px 8px; font-size: 12px; }
        .btn:disabled { opacity: 0.5; cursor: not-allowed; }

        .app-body { display: flex; height: calc(100vh - var(--header-height)); }

        .sidebar {
            width: var(--sidebar-width);
            background: var(--bg-secondary);
            border-right: 1px solid var(--border);
            display: flex;
            flex-direction: column;
            overflow: hidden;
        }

        .sidebar-section { padding: 12px; border-bottom: 1px solid var(--border); }
        .sidebar-section h3 { font-size: 11px; text-transform: uppercase; color: var(--text-secondary); margin-bottom: 8px; }

        .drive-filter { display: flex; flex-wrap: wrap; gap: 6px; }
        .drive-checkbox { display: flex; align-items: center; gap: 4px; font-size: 12px; }
        .drive-checkbox input { width: 14px; height: 14px; }

        .repo-list { flex: 1; overflow-y: auto; padding: 8px; }

        .repo-item {
            padding: 10px;
            background: var(--bg-primary);
            border-radius: 6px;
            margin-bottom: 6px;
            cursor: pointer;
            transition: all 0.2s;
        }

        .repo-item:hover { background: var(--bg-hover); }
        .repo-item.active { border: 2px solid var(--accent); }

        .repo-name { font-weight: 600; font-size: 13px; margin-bottom: 3px; word-break: break-all; }
        .repo-meta { font-size: 11px; color: var(--text-secondary); display: flex; gap: 8px; }
        .repo-size { color: var(--warning); font-weight: 500; }

        .repo-group { margin-bottom: 8px; }
        .repo-group-header {
            display: flex; justify-content: space-between; align-items: center;
            padding: 6px 10px; font-size: 12px; font-weight: 600;
            color: var(--text-secondary); cursor: pointer;
            background: var(--bg-secondary); border-radius: 6px; margin-bottom: 4px;
        }
        .repo-group-header:hover { background: var(--bg-hover); }
        .repo-group.collapsed .repo-group-list { display: none; }
        .repo-badge {
            display: inline-block; font-size: 9px; font-weight: 700;
            padding: 1px 5px; border-radius: 3px; vertical-align: middle; margin-right: 4px;
        }
        .repo-badge.home { background: #7c3aed22; color: #a78bfa; border: 1px solid #7c3aed44; }

        .main-content { flex: 1; overflow-y: auto; padding: 15px; }

        .stats-grid { display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px; margin-bottom: 15px; }

        .stat-card {
            background: var(--bg-secondary);
            border-radius: 8px;
            padding: 15px;
            text-align: center;
        }

        .stat-value { font-size: 24px; font-weight: 700; color: var(--accent); margin-bottom: 3px; }
        .stat-label { font-size: 12px; color: var(--text-secondary); }

        .charts-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 15px; margin-bottom: 15px; }

        .chart-card {
            background: var(--bg-secondary);
            border-radius: 8px;
            padding: 15px;
        }

        .chart-card h3 { font-size: 14px; margin-bottom: 10px; }

        .detail-header {
            background: var(--bg-secondary);
            border-radius: 8px;
            padding: 15px;
            margin-bottom: 15px;
        }

        .detail-header h2 { font-size: 20px; margin-bottom: 8px; }
        .detail-path { font-size: 12px; color: var(--text-secondary); font-family: monospace; word-break: break-all; }
        .detail-stats { display: flex; gap: 15px; margin-top: 10px; flex-wrap: wrap; }
        .detail-stat { font-size: 13px; }
        .detail-stat span { font-weight: 600; color: var(--accent); }

        .tabs { display: flex; gap: 5px; margin-bottom: 12px; border-bottom: 1px solid var(--border); padding-bottom: 8px; }
        .tab { padding: 6px 12px; background: transparent; border: none; color: var(--text-secondary); cursor: pointer; border-radius: 6px 6px 0 0; font-size: 13px; }
        .tab.active { background: var(--bg-secondary); color: var(--text-primary); }
        .tab:hover { color: var(--text-primary); }

        .subtabs { display: flex; gap: 5px; margin-bottom: 12px; border-bottom: 1px solid var(--border); padding-bottom: 8px; }
        .subtab { padding: 6px 14px; background: transparent; border: none; color: var(--text-secondary); cursor: pointer; border-radius: 6px 6px 0 0; font-size: 13px; }
        .subtab.active { background: var(--bg-secondary); color: var(--text-primary); }
        .subtab:hover { color: var(--text-primary); }

        .markdown-body { font-size: 13px; line-height: 1.6; color: var(--text-primary); word-wrap: break-word; overflow-wrap: anywhere; }
        .markdown-body h1, .markdown-body h2, .markdown-body h3, .markdown-body h4 { margin: 16px 0 8px; font-weight: 600; line-height: 1.3; }
        .markdown-body h1 { font-size: 20px; border-bottom: 1px solid var(--border); padding-bottom: 6px; }
        .markdown-body h2 { font-size: 17px; border-bottom: 1px solid var(--border); padding-bottom: 4px; }
        .markdown-body h3 { font-size: 15px; }
        .markdown-body p { margin: 8px 0; }
        .markdown-body ul, .markdown-body ol { margin: 8px 0; padding-left: 24px; }
        .markdown-body li { margin: 4px 0; }
        .markdown-body code { background: var(--bg-secondary); padding: 2px 5px; border-radius: 4px; font-family: 'Consolas', monospace; font-size: 12px; }
        .markdown-body pre { background: var(--bg-secondary); padding: 12px; border-radius: 6px; overflow-x: auto; margin: 10px 0; }
        .markdown-body pre code { background: transparent; padding: 0; }
        .markdown-body a { color: var(--accent, #3b82f6); text-decoration: none; }
        .markdown-body a:hover { text-decoration: underline; }
        .markdown-body blockquote { border-left: 3px solid var(--border); margin: 8px 0; padding: 4px 12px; color: var(--text-secondary); }
        .markdown-body table { border-collapse: collapse; margin: 10px 0; }
        .markdown-body th, .markdown-body td { border: 1px solid var(--border); padding: 6px 10px; font-size: 12px; }
        .markdown-body img { max-width: 100%; height: auto; }

        .data-table { width: 100%; border-collapse: collapse; }
        .data-table th, .data-table td { padding: 8px 10px; text-align: left; border-bottom: 1px solid var(--border); font-size: 12px; }
        .data-table th { background: var(--bg-secondary); font-weight: 600; color: var(--text-secondary); position: sticky; top: 0; }
        .data-table tr:hover { background: var(--bg-hover); }
        .commit-hash { font-family: monospace; color: var(--accent); font-size: 11px; }

        .modal-overlay {
            position: fixed; top: 0; left: 0; right: 0; bottom: 0;
            background: rgba(0,0,0,0.7); display: flex; align-items: center; justify-content: center; z-index: 1000;
        }

        .modal { background: var(--bg-secondary); border-radius: 8px; padding: 20px; width: 400px; max-width: 90vw; }
        .modal h3 { font-size: 16px; margin-bottom: 15px; }

        .form-group { margin-bottom: 12px; }
        .form-group label { display: block; font-size: 12px; color: var(--text-secondary); margin-bottom: 4px; }
        .form-group input, .form-group select { width: 100%; padding: 8px; background: var(--bg-primary); border: 1px solid var(--border); border-radius: 6px; color: var(--text-primary); font-size: 13px; }
        .form-actions { display: flex; gap: 8px; justify-content: flex-end; margin-top: 15px; }

        .actions-bar { display: flex; gap: 8px; margin-bottom: 15px; flex-wrap: wrap; }

        .loading { display: flex; align-items: center; justify-content: center; padding: 40px; color: var(--text-secondary); }
        .spinner { width: 20px; height: 20px; border: 2px solid var(--border); border-top-color: var(--accent); border-radius: 50%; animation: spin 1s linear infinite; margin-right: 8px; }
        @keyframes spin { to { transform: rotate(360deg); } }

        .toast {
            position: fixed; bottom: 20px; right: 20px; background: var(--bg-secondary);
            border: 1px solid var(--border); border-radius: 6px; padding: 12px 16px; font-size: 13px; z-index: 1000;
        }

        .toast.success { border-color: var(--success); }
        .toast.error { border-color: var(--danger); }

        ::-webkit-scrollbar { width: 6px; }
        ::-webkit-scrollbar-track { background: var(--bg-primary); }
        ::-webkit-scrollbar-thumb { background: var(--border); border-radius: 3px; }
        ::-webkit-scrollbar-thumb:hover { background: var(--text-secondary); }

        .search-input {
            width: 100%; padding: 8px; background: var(--bg-primary); border: 1px solid var(--border);
            border-radius: 6px; color: var(--text-primary); font-size: 12px; margin-bottom: 8px;
        }

        .search-input:focus { outline: none; border-color: var(--accent); }

        .ssh-section { padding: 12px; border-top: 1px solid var(--border); }
        .ssh-session-item { padding: 8px; background: var(--bg-primary); border-radius: 6px; margin-top: 6px; font-size: 12px; }
        .ssh-session-item .host { font-weight: 600; }
        .ssh-session-item .os { color: var(--text-secondary); font-size: 11px; }

        /* 项目详情样式 */
        .project-info { display: grid; grid-template-columns: 1fr 1fr; gap: 15px; }
        .info-card { background: var(--bg-secondary); border-radius: 8px; padding: 15px; }
        .info-card h4 { font-size: 14px; margin-bottom: 10px; color: var(--accent); }

        .file-tree {
            background: var(--bg-primary); border-radius: 6px; padding: 12px;
            font-family: 'Cascadia Code', 'Fira Code', monospace; font-size: 12px;
            max-height: 400px; overflow-y: auto; white-space: pre; line-height: 1.5;
        }

        .readme-content {
            background: var(--bg-primary); border-radius: 6px; padding: 12px;
            font-size: 13px; max-height: 400px; overflow-y: auto; white-space: pre-wrap; line-height: 1.6;
        }

        .language-bar { display: flex; height: 20px; border-radius: 4px; overflow: hidden; margin-bottom: 8px; }
        .language-bar div { height: 100%; transition: width 0.3s; }
        .language-legend { display: flex; flex-wrap: wrap; gap: 8px; font-size: 11px; }
        .language-legend-item { display: flex; align-items: center; gap: 4px; }
        .language-dot { width: 10px; height: 10px; border-radius: 50%; }

        /* 侧边栏标签页 */
        .sidebar-tab {
            flex: 1; padding: 8px 0; text-align: center; font-size: 12px; font-weight: 600;
            background: transparent; border: none; color: var(--text-secondary); cursor: pointer;
            border-bottom: 2px solid transparent; transition: all 0.2s;
        }
        .sidebar-tab:hover { color: var(--text-primary); background: var(--bg-secondary); }
        .sidebar-tab.active { color: var(--accent); border-bottom-color: var(--accent); }
        /* 服务器仓库项 */
        .server-repo-item {
            padding: 6px 8px; margin: 2px 0; border-radius: 4px; cursor: pointer;
            font-size: 11px; transition: background 0.15s;
        }
        .server-repo-item:hover { background: var(--bg-secondary); }
        .server-repo-item.active { background: var(--accent-bg, rgba(79,140,255,0.15)); }
        /* 终端日志 */
        #terminalBody::-webkit-scrollbar { width: 6px; }
        #terminalBody::-webkit-scrollbar-thumb { background: #30363d; border-radius: 3px; }

        /* 固定高度容器 */
        .fixed-height { height: calc(100vh - var(--header-height) - 30px); overflow-y: auto; }
        .chart-container { height: 250px; }
    </style>
</head>
<body>
    <header>
        <h1><span>Git</span> Visual Manager v2.0</h1>
        <div class="header-actions">
            <div id="backendStatus" style="display:flex; align-items:center; gap:6px; margin-right:8px; font-size:12px; color:var(--text-secondary);">
                <span class="status-dot" style="width:8px; height:8px; border-radius:50%; background:#f59e0b; display:inline-block;"></span>
                <span class="status-text">连接中...</span>
            </div>
            <button class="btn btn-outline btn-sm" onclick="loadBackup()">加载备份</button>
            <button class="btn btn-outline btn-sm" onclick="saveBackup()">保存备份</button>
            <button class="btn btn-outline btn-sm" onclick="switchSidebarTab('server')">SSH 管理</button>
            <button class="btn btn-outline btn-sm" onclick="showSettingsModal()" title="设置">&#9881;</button>
            <button class="btn btn-primary btn-sm" onclick="startScan()">开始扫描</button>
        </div>
    </header>

    <div id="scanProgress" style="display:none; position:fixed; top:60px; right:20px; z-index:1000; width:360px; background:var(--bg-secondary); border:1px solid var(--border); border-radius:8px; padding:14px 16px; box-shadow:0 4px 16px rgba(0,0,0,0.3);">
        <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:8px;">
            <strong style="font-size:13px;">扫描进行中</strong>
            <span id="scanProgressPercent" style="font-size:12px; color:var(--text-secondary);">0%</span>
        </div>
        <div style="height:6px; background:var(--bg-primary); border-radius:3px; overflow:hidden; margin-bottom:8px;">
            <div id="scanProgressBar" style="height:100%; width:0%; background:var(--accent, #4f8cff); transition:width 0.3s;"></div>
        </div>
        <div style="font-size:11px; color:var(--text-secondary); line-height:1.6;">
            <div>驱动器: <span id="scanProgressDrive">-</span> (<span id="scanProgressDrives">0/0</span>)</div>
            <div>已发现仓库: <span id="scanProgressFound">0</span></div>
            <div style="overflow:hidden; text-overflow:ellipsis; white-space:nowrap;">路径: <span id="scanProgressPath">-</span></div>
        </div>
    </div>


    <div class="app-body">
        <aside class="sidebar">
            <!-- 标签页切换 -->
            <div style="display:flex; border-bottom:1px solid var(--border); margin-bottom:0;">
                <button id="tabLocal" class="sidebar-tab active" onclick="switchSidebarTab('local')">本机</button>
                <button id="tabServer" class="sidebar-tab" onclick="switchSidebarTab('server')">服务器</button>
            </div>

            <!-- 本机模式 -->
            <div id="sidebarLocal" style="flex:1; overflow-y:auto; padding:0 8px 8px;">
                <div class="sidebar-section">
                    <h3 style="display: flex; justify-content: space-between; align-items: center;">驱动器 <button class="btn btn-outline btn-sm" onclick="refreshDrives()" style="padding: 2px 6px; font-size: 10px;">刷新</button></h3>
                    <div class="drive-filter" id="driveFilter"></div>
                    <div style="margin-top: 8px; display: flex; gap: 8px;">
                        <div style="flex: 1;">
                            <label style="font-size: 11px; color: var(--text-secondary);">深度</label>
                            <input type="number" id="scanDepth" value="5" min="1" max="10" style="width: 100%; padding: 4px; background: var(--bg-primary); border: 1px solid var(--border); border-radius: 4px; color: var(--text-primary); font-size: 12px;">
                        </div>
                        <div style="flex: 1;">
                            <label style="font-size: 11px; color: var(--text-secondary);">线程</label>
                            <input type="number" id="scanWorkers" value="4" min="1" max="8" style="width: 100%; padding: 4px; background: var(--bg-primary); border: 1px solid var(--border); border-radius: 4px; color: var(--text-primary); font-size: 12px;">
                        </div>
                    </div>
                    <div style="margin-top: 8px;">
                        <input type="text" class="search-input" id="incrementalInput" placeholder="增量扫描目录，逗号分隔">
                        <button class="btn btn-outline btn-sm" style="width: 100%;" onclick="incrementalScan()">增量扫描</button>
                    </div>
                </div>
                <div class="sidebar-section">
                    <h3>仓库 (<span id="repoCount">0</span>)</h3>
                    <input type="text" class="search-input" placeholder="搜索..." oninput="filterRepos(this.value)">
                    <select id="sortSelect" onchange="sortRepos(this.value)" style="width: 100%; padding: 6px; background: var(--bg-primary); border: 1px solid var(--border); border-radius: 4px; color: var(--text-primary); font-size: 11px;">
                        <option value="size">按大小</option>
                        <option value="commits">按提交数</option>
                        <option value="name">按名称</option>
                        <option value="date">按日期</option>
                    </select>
                    <label style="display:flex; align-items:center; gap:6px; margin-top:8px; font-size:11px; color:var(--text-secondary); cursor:pointer;">
                        <input type="checkbox" id="showEmpty" onchange="loadRepos()" style="cursor:pointer;"> 显示空仓库
                    </label>
                </div>
                <div class="repo-list" id="repoList"></div>
            </div>

            <!-- 服务器模式 -->
            <div id="sidebarServer" style="flex:1; overflow-y:auto; padding:0 8px 8px; display:none;">
                <div class="sidebar-section" style="padding-top:8px;">
                    <h3 style="display:flex; justify-content:space-between; align-items:center;">
                        SSH 服务器
                        <button class="btn btn-primary btn-sm" style="font-size:10px; padding:2px 8px;" onclick="showSSHModal()">+ 新建</button>
                    </h3>
                    <div id="sshServerList"></div>
                </div>
            </div>

            <!-- 终端日志面板 -->
            <div id="terminalPanel" style="border-top:1px solid var(--border); display:none;">
                <div style="display:flex; justify-content:space-between; align-items:center; padding:6px 8px; cursor:pointer; background:var(--bg-secondary);" onclick="toggleTerminal()">
                    <span style="font-size:11px; font-weight:600; color:var(--text-secondary);">终端日志</span>
                    <span id="terminalToggle" style="font-size:10px; color:var(--text-secondary);">&#9650;</span>
                </div>
                <div id="terminalBody" style="max-height:200px; overflow-y:auto; background:#0d1117; padding:8px; font-family:monospace; font-size:11px; line-height:1.5; color:#c9d1d9; display:none;">
                    <div id="terminalContent"></div>
                </div>
            </div>
        </aside>

        <main class="main-content" id="mainContent">
            <div class="loading" id="loading">
                <div class="spinner"></div>
                <span>正在加载数据...</span>
            </div>
        </main>
    </div>

    <!-- SSH Modal -->
    <div class="modal-overlay" id="sshModal" style="display: none;">
        <div class="modal">
            <h3>SSH 连接</h3>
            <div class="form-group">
                <label>主机</label>
                <input type="text" id="sshHost" placeholder="192.168.1.100">
            </div>
            <div class="form-group">
                <label>端口</label>
                <input type="number" id="sshPort" value="22">
            </div>
            <div class="form-group">
                <label>用户名</label>
                <input type="text" id="sshUsername" value="root">
            </div>
            <div class="form-group">
                <label>密码</label>
                <div style="position:relative;">
                    <input type="password" id="sshPassword" style="width:100%; padding-right:36px;">
                    <button type="button" onclick="togglePasswordVis('sshPassword', this)" style="position:absolute; right:6px; top:50%; transform:translateY(-50%); background:none; border:none; color:var(--text-secondary); cursor:pointer; font-size:14px; padding:2px;">&#128065;</button>
                </div>
            </div>
            <div class="form-group">
                <label>私钥路径 (可选)</label>
                <input type="text" id="sshKeyPath" placeholder="~/.ssh/id_rsa">
            </div>
            <div class="form-group">
                <label>代理类型 (可选)</label>
                <select id="sshProxyType" onchange="toggleSSHProxyFields()" style="width:100%; padding:8px; background:var(--bg-primary); border:1px solid var(--border); border-radius:4px; color:var(--text-primary);">
                    <option value="">无</option>
                    <option value="http">HTTP 代理</option>
                    <option value="socks5">SOCKS5 代理</option>
                    <option value="jump">跳板机 (ProxyJump)</option>
                </select>
            </div>
            <div id="sshProxyFields" style="display:none;">
                <div class="form-group">
                    <label>代理地址</label>
                    <input type="text" id="sshProxyHost" placeholder="127.0.0.1">
                </div>
                <div class="form-group">
                    <label>代理端口</label>
                    <input type="number" id="sshProxyPort" placeholder="1080">
                </div>
                <div class="form-group">
                    <label>代理用户名 (可选)</label>
                    <input type="text" id="sshProxyUsername">
                </div>
                <div class="form-group">
                    <label>代理密码 (可选)</label>
                    <input type="password" id="sshProxyPassword">
                </div>
            </div>
            <div id="sshJumpFields" style="display:none;">
                <div class="form-group">
                    <label>跳板机地址</label>
                    <input type="text" id="sshJumpHost" placeholder="jump.example.com">
                </div>
                <div class="form-group">
                    <label>跳板机端口</label>
                    <input type="number" id="sshJumpPort" value="22">
                </div>
                <div class="form-group">
                    <label>跳板机用户名</label>
                    <input type="text" id="sshJumpUsername" placeholder="root">
                </div>
                <div class="form-group">
                    <label>跳板机密码 (可选)</label>
                    <input type="password" id="sshJumpPassword">
                </div>
                <div class="form-group">
                    <label>跳板机私钥路径 (可选)</label>
                    <input type="text" id="sshJumpKeyPath" placeholder="~/.ssh/id_rsa">
                </div>
            </div>
            <div class="form-actions">
                <button class="btn btn-outline" onclick="hideSSHModal()">取消</button>
                <button class="btn btn-outline" onclick="saveSSHServer()">保存</button>
                <button class="btn btn-primary" onclick="connectSSH()">连接</button>
            </div>
        </div>
    </div>

    <!-- Settings Modal -->
    <div class="modal-overlay" id="settingsModal" style="display: none;">
        <div class="modal">
            <h3>设置</h3>
            <div class="form-group">
                <label>索引模式</label>
                <select id="indexModeSelect" style="width:100%; padding:8px; background:var(--bg-primary); border:1px solid var(--border); border-radius:4px; color:var(--text-primary);">
                    <option value="standard">标准索引（默认，LIKE 模糊搜索）</option>
                    <option value="fts5">全文搜索（FTS5，分词更快）</option>
                </select>
                <div style="font-size:11px; color:var(--text-secondary); margin-top:6px;">
                    标准索引适合大多数场景；全文搜索在仓库数量很多时检索更快。切换后会重建索引。
                </div>
            </div>
            <div class="form-actions">
                <button class="btn btn-outline" onclick="hideSettingsModal()">取消</button>
                <button class="btn btn-primary" onclick="saveSettings()">保存</button>
            </div>
        </div>
    </div>

    <script>
        const state = { repos: [], filteredRepos: [], selectedRepo: null, charts: {}, tabData: {}, sshServers: [], sshConnected: {}, sshScanResults: {}, terminalLogSince: {}, searchQuery: '', _searchTimer: null };

        async function api(method, path, body = null) {
            const opts = { method, headers: { 'Content-Type': 'application/json' } };
            if (body) opts.body = JSON.stringify(body);
            let res;
            try {
                res = await fetch(path, opts);
            } catch (netErr) {
                setBackendStatus('offline');
                throw new Error('无法连接后端服务，请确认服务已启动');
            }
            setBackendStatus('online');
            if (!res.ok) {
                const err = await res.json().catch(() => ({}));
                const detail = err.detail || `HTTP ${res.status} ${res.statusText || ''}`.trim();
                throw new Error(detail);
            }
            return res.json();
        }

        function setBackendStatus(status) {
            const el = document.getElementById('backendStatus');
            if (!el) return;
            const dot = el.querySelector('.status-dot');
            const txt = el.querySelector('.status-text');
            if (status === 'online') {
                dot.style.background = '#22c55e';
                txt.textContent = '后端已连接';
            } else if (status === 'offline') {
                dot.style.background = '#ef4444';
                txt.textContent = '后端未连接';
            } else {
                dot.style.background = '#f59e0b';
                txt.textContent = '连接中...';
            }
        }

        function formatBytes(bytes) {
            if (!bytes) return '0 B';
            const units = ['B', 'KB', 'MB', 'GB', 'TB'];
            let i = 0;
            while (bytes >= 1024 && i < units.length - 1) { bytes /= 1024; i++; }
            return bytes.toFixed(2) + ' ' + units[i];
        }

        function formatDate(d) { return d ? new Date(d).toLocaleString('zh-CN') : '-'; }
        function formatNumber(n) { return n.toLocaleString('zh-CN'); }

        /* --- 侧边栏标签页切换 --- */
        function switchSidebarTab(tab) {
            document.getElementById('tabLocal').classList.toggle('active', tab === 'local');
            document.getElementById('tabServer').classList.toggle('active', tab === 'server');
            document.getElementById('sidebarLocal').style.display = tab === 'local' ? '' : 'none';
            document.getElementById('sidebarServer').style.display = tab === 'server' ? '' : 'none';
            if (tab === 'server') loadSSHServers();
        }

        /* --- 终端日志面板 --- */
        function toggleTerminal() {
            const body = document.getElementById('terminalBody');
            const arrow = document.getElementById('terminalToggle');
            const show = body.style.display === 'none';
            body.style.display = show ? 'block' : 'none';
            arrow.innerHTML = show ? '&#9660;' : '&#9650;';
        }

        function showTerminal(sessionId) {
            state._termSessionId = sessionId;
            state.terminalLogSince[sessionId] = 0;
            document.getElementById('terminalContent').innerHTML = '';
            document.getElementById('terminalPanel').style.display = '';
            document.getElementById('terminalBody').style.display = 'block';
            document.getElementById('terminalToggle').innerHTML = '&#9660;';
            pollTerminalLogs(sessionId);
        }

        async function pollTerminalLogs(sessionId) {
            try {
                const since = state.terminalLogSince[sessionId] || 0;
                const d = await api('GET', `/api/ssh/sessions/${sessionId}/logs?since=${since}`);
                const el = document.getElementById('terminalContent');
                for (const line of d.logs) {
                    const div = document.createElement('div');
                    div.textContent = line;
                    el.appendChild(div);
                }
                state.terminalLogSince[sessionId] = since + d.logs.length;
                const body = document.getElementById('terminalBody');
                body.scrollTop = body.scrollHeight;
                // 继续轮询
                if (state._termSessionId === sessionId) {
                    setTimeout(() => pollTerminalLogs(sessionId), 1000);
                }
            } catch (e) {}
        }

        async function loadDrives() {
            try {
                const data = await api('GET', '/api/drives');
                document.getElementById('driveFilter').innerHTML = data.drives.map(d =>
                    `<label class="drive-checkbox"><input type="checkbox" value="${d.letter}" checked> ${d.letter}: (${d.free_formatted})</label>`
                ).join('');
            } catch (e) { console.error(e); }
        }

        async function refreshDrives() {
            showToast('正在刷新驱动器...', 'info');
            await loadDrives();
            showToast('驱动器已刷新', 'success');
        }

        async function startScan() {
            const drives = Array.from(document.querySelectorAll('#driveFilter input:checked')).map(cb => cb.value).join(',');
            const depth = document.getElementById('scanDepth').value;
            const workers = document.getElementById('scanWorkers').value;
            if (!drives) { showToast('请选择驱动器', 'error'); return; }

            try {
                await api('GET', `/api/scan/start?drives=${drives}&depth=${depth}&workers=${workers}`);
                showScanProgress();
                const pollId = setInterval(async () => {
                    const data = await api('GET', '/api/scan/status');
                    updateScanProgress(data);
                    if (data.status !== 'running') {
                        clearInterval(pollId);
                        hideScanProgress();
                        if (data.status === 'success') { await loadRepos(); showToast(`扫描完成，发现 ${data.repos_found} 个仓库`, 'success'); }
                        else if (data.status === 'error') showToast(`扫描失败: ${data.error || '未知错误'}`, 'error');
                    }
                }, 500);
            } catch (e) { showToast(e.message, 'error'); }
        }

        function showScanProgress() { document.getElementById('scanProgress').style.display = 'block'; }
        function hideScanProgress() { document.getElementById('scanProgress').style.display = 'none'; }
        function updateScanProgress(data) {
            const total = data.drives_total || 0;
            const scanned = data.drives_scanned || 0;
            const pct = total > 0 ? Math.round(scanned / total * 100) : 0;
            document.getElementById('scanProgressPercent').textContent = pct + '%';
            document.getElementById('scanProgressBar').style.width = pct + '%';
            document.getElementById('scanProgressDrive').textContent = data.current_drive || '-';
            document.getElementById('scanProgressDrives').textContent = `${scanned}/${total}`;
            document.getElementById('scanProgressFound').textContent = data.repos_found || 0;
            document.getElementById('scanProgressPath').textContent = data.current_path || '-';
        }

        async function incrementalScan() {
            const dirs = document.getElementById('incrementalInput').value;
            if (!dirs) { showToast('请输入目录', 'error'); return; }
            try {
                await api('GET', `/api/scan/incremental?directories=${encodeURIComponent(dirs)}`);
                const pollId = setInterval(async () => {
                    const data = await api('GET', '/api/scan/status');
                    if (data.status !== 'running') { clearInterval(pollId); await loadRepos(); }
                }, 500);
            } catch (e) { showToast(e.message, 'error'); }
        }

        async function loadRepos() {
            try {
                const showEmpty = document.getElementById('showEmpty');
                const hideEmpty = showEmpty ? !showEmpty.checked : true;
                const q = encodeURIComponent(state.searchQuery || '');
                const data = await api('GET', `/api/repos?sort_by=${document.getElementById('sortSelect').value}&page_size=200&hide_empty=${hideEmpty}&q=${q}`);
                state.repos = data.repos;
                state.filteredRepos = data.repos;
                renderRepoList();
                renderDashboard();
            } catch (e) { console.error(e); }
        }

        function renderRepoList() {
            const repos = state.filteredRepos;
            document.getElementById('repoCount').textContent = repos.length;

            const homeRepos = repos.filter(r => r.repo_type === 'home');
            const projectRepos = repos.filter(r => r.repo_type !== 'home');

            function renderGroup(title, icon, group) {
                if (!group.length) return '';
                const totalSize = group.reduce((s, r) => s + r.total_size_bytes, 0);
                return `<div class="repo-group">
                    <div class="repo-group-header" onclick="this.parentElement.classList.toggle('collapsed')">
                        <span>${icon} ${title}</span>
                        <span style="font-size:11px; color:var(--text-secondary);">${group.length}个 · ${formatBytes(totalSize)}</span>
                    </div>
                    <div class="repo-group-list">${group.map(r =>
                        `<div class="repo-item ${state.selectedRepo?.path_hash === r.path_hash ? 'active' : ''}" onclick="selectRepo('${r.path_hash}')">
                            <div class="repo-name">${r.repo_type === 'home' ? '<span class="repo-badge home">HOME</span> ' : ''}${r.name}</div>
                            <div class="repo-meta"><span class="repo-size">${formatBytes(r.total_size_bytes)}</span><span>${r.commit_count} 提交</span><span>${r.branch_count} 分支</span></div>
                        </div>`
                    ).join('')}</div>
                </div>`;
            }

            document.getElementById('repoList').innerHTML =
                renderGroup('用户目录仓库', '🏠', homeRepos) +
                renderGroup('项目仓库', '📁', projectRepos);
        }

        function filterRepos(q) {
            // 服务端搜索（防抖），突破 200 条客户端限制
            state.searchQuery = q;
            clearTimeout(state._searchTimer);
            state._searchTimer = setTimeout(() => loadRepos(), 300);
        }

        function sortRepos(by) {
            const s = { size: (a,b) => b.total_size_bytes - a.total_size_bytes, commits: (a,b) => b.commit_count - a.commit_count, name: (a,b) => a.name.localeCompare(b.name), date: (a,b) => (b.last_commit_date||'').localeCompare(a.last_commit_date||'') };
            state.filteredRepos.sort(s[by] || s.size);
            renderRepoList();
        }

        function renderDashboard() {
            const repos = state.repos;
            const totalSize = repos.reduce((s, r) => s + r.total_size_bytes, 0);
            const totalCommits = repos.reduce((s, r) => s + r.commit_count, 0);

            // 按类型分类
            const homeRepos = repos.filter(r => r.repo_type === 'home');
            const projectRepos = repos.filter(r => r.repo_type !== 'home');
            const homeSize = homeRepos.reduce((s, r) => s + r.total_size_bytes, 0);
            const projectSize = projectRepos.reduce((s, r) => s + r.total_size_bytes, 0);

            // 服务器统计
            const connectedServers = Object.values(state.sshConnected);
            let remoteRepoCount = 0, remoteTotalSize = 0, remoteTotalCommits = 0;
            for (const conn of connectedServers) {
                const scanRepos = state.sshScanResults[conn.session_id] || [];
                remoteRepoCount += scanRepos.length;
                for (const r of scanRepos) {
                    remoteTotalSize += r.total_size_bytes || 0;
                    remoteTotalCommits += r.commit_count || 0;
                }
            }

            const serverStatsHtml = connectedServers.length > 0 ? `
                <div style="margin-top:24px;">
                    <h3 style="font-size:14px; margin-bottom:12px; color:var(--text-secondary);">远程服务器</h3>
                    <div class="stats-grid">
                        <div class="stat-card"><div class="stat-value">${connectedServers.length}</div><div class="stat-label">已连接</div></div>
                        <div class="stat-card"><div class="stat-value">${formatNumber(remoteRepoCount)}</div><div class="stat-label">远程仓库</div></div>
                        <div class="stat-card"><div class="stat-value">${formatBytes(remoteTotalSize)}</div><div class="stat-label">远程大小</div></div>
                        <div class="stat-card"><div class="stat-value">${formatNumber(remoteTotalCommits)}</div><div class="stat-label">远程提交</div></div>
                    </div>
                    <div style="display:grid; gap:8px; margin-top:12px;">
                        ${connectedServers.map(conn => {
                            const sys = conn.system_info || {};
                            const scanRepos = state.sshScanResults[conn.session_id] || [];
                            const cfg = conn.config || {};
                            return `<div style="display:flex; justify-content:space-between; align-items:center; padding:10px 14px; background:var(--bg-secondary); border:1px solid var(--border); border-radius:6px; font-size:12px;">
                                <div>
                                    <div style="font-weight:600;">${cfg.username}@${cfg.host}:${cfg.port}</div>
                                    <div style="color:var(--text-secondary); margin-top:2px;">${sys.system_type || ''} ${sys.hostname ? '('+sys.hostname+')' : ''} ${sys.cpu_cores ? '| '+sys.cpu_cores+'核' : ''} ${sys.memory_total_mb ? '| '+sys.memory_used_mb+'/'+sys.memory_total_mb+'MB' : ''}</div>
                                </div>
                                <div style="display:flex; gap:16px; color:var(--text-secondary);">
                                    <span>${scanRepos.length} 仓库</span>
                                    <span>${formatBytes(scanRepos.reduce((s,r) => s + (r.total_size_bytes||0), 0))}</span>
                                </div>
                            </div>`;
                        }).join('')}
                    </div>
                </div>
            ` : '';

            document.getElementById('mainContent').innerHTML = `
                <div style="padding:24px;">
                    <h3 style="font-size:14px; margin-bottom:12px; color:var(--text-secondary);">本机</h3>
                    <div class="stats-grid">
                        <div class="stat-card"><div class="stat-value">${formatNumber(repos.length)}</div><div class="stat-label">仓库</div></div>
                        <div class="stat-card"><div class="stat-value">${formatBytes(totalSize)}</div><div class="stat-label">总大小</div></div>
                        <div class="stat-card"><div class="stat-value">${formatNumber(totalCommits)}</div><div class="stat-label">提交</div></div>
                        <div class="stat-card"><div class="stat-value">${formatNumber(repos.reduce((s,r) => s + r.branch_count, 0))}</div><div class="stat-label">分支</div></div>
                    </div>
                    ${homeRepos.length > 0 ? `
                    <div style="margin-top:16px; margin-bottom:16px;">
                        <h3 style="font-size:14px; margin-bottom:12px; color:var(--text-secondary);">仓库分类</h3>
                        <div class="stats-grid">
                            <div class="stat-card" style="border-left:3px solid #a78bfa;">
                                <div class="stat-value" style="color:#a78bfa;">${formatBytes(homeSize)}</div>
                                <div class="stat-label">🏠 用户目录仓库</div>
                                <div style="font-size:11px; color:var(--text-secondary); margin-top:4px;">${homeRepos.length} 个仓库</div>
                            </div>
                            <div class="stat-card" style="border-left:3px solid var(--accent);">
                                <div class="stat-value">${formatBytes(projectSize)}</div>
                                <div class="stat-label">📁 项目仓库</div>
                                <div style="font-size:11px; color:var(--text-secondary); margin-top:4px;">${projectRepos.length} 个仓库</div>
                            </div>
                            <div class="stat-card" style="border-left:3px solid var(--warning);">
                                <div class="stat-value">${formatNumber(homeRepos.reduce((s,r) => s + r.commit_count, 0))}</div>
                                <div class="stat-label">用户目录提交</div>
                            </div>
                            <div class="stat-card" style="border-left:3px solid var(--success);">
                                <div class="stat-value">${formatNumber(projectRepos.reduce((s,r) => s + r.commit_count, 0))}</div>
                                <div class="stat-label">项目提交</div>
                            </div>
                        </div>
                        ${homeSize > 1e9 ? `<div style="padding:10px 14px; background:#7c3aed11; border:1px solid #7c3aed33; border-radius:6px; font-size:12px; margin-top:8px;">
                            ⚠️ 用户目录仓库占用 <b>${formatBytes(homeSize)}</b> 空间，建议执行 GC 压缩释放空间。点击侧边栏中的用户目录仓库查看详情和操作。
                        </div>` : ''}
                    </div>` : ''}
                    <div class="charts-grid">
                        <div class="chart-card"><h3>空间分布</h3><div class="chart-container"><canvas id="sizeChart"></canvas></div></div>
                        <div class="chart-card"><h3>Top 10</h3><div class="chart-container"><canvas id="topChart"></canvas></div></div>
                    </div>
                    ${serverStatsHtml}
                </div>`;

            renderSizeChart(repos);
            renderTopChart(repos);
        }

        function renderSizeChart(repos) {
            const top = [...repos].sort((a,b) => b.total_size_bytes - a.total_size_bytes).slice(0, 10);
            const other = repos.slice(10).reduce((s, r) => s + r.total_size_bytes, 0);
            let colorIdx = 0;
            const baseColors = ['#3b82f6','#ef4444','#22c55e','#f59e0b','#8b5cf6','#ec4899','#14b8a6','#f97316','#06b6d4','#84cc16'];
            const colors = top.map(r => r.repo_type === 'home' ? '#a78bfa' : baseColors[colorIdx++ % baseColors.length]);

            if (state.charts.size) state.charts.size.destroy();
            state.charts.size = new Chart(document.getElementById('sizeChart'), {
                type: 'doughnut',
                data: { labels: [...top.map(r => r.name + (r.repo_type === 'home' ? ' 🏠' : '')), '其他'], datasets: [{ data: [...top.map(r => r.total_size_bytes), other], backgroundColor: [...colors, '#6b7280'] }] },
                options: { responsive: true, maintainAspectRatio: false, plugins: { legend: { position: 'right', labels: { color: '#94a3b8', font: { size: 10 } } }, tooltip: { callbacks: { label: c => `${c.label}: ${formatBytes(c.raw)}` } } } }
            });
        }

        function renderTopChart(repos) {
            const top = [...repos].sort((a,b) => b.total_size_bytes - a.total_size_bytes).slice(0, 10);
            if (state.charts.top) state.charts.top.destroy();
            state.charts.top = new Chart(document.getElementById('topChart'), {
                type: 'bar',
                data: { labels: top.map(r => r.name + (r.repo_type === 'home' ? ' 🏠' : '')), datasets: [{ data: top.map(r => r.total_size_bytes), backgroundColor: top.map(r => r.repo_type === 'home' ? '#a78bfa' : r.total_size_bytes > 1e9 ? '#ef4444' : r.total_size_bytes > 5e8 ? '#f59e0b' : '#22c55e') }] },
                options: { responsive: true, maintainAspectRatio: false, indexAxis: 'y', plugins: { legend: { display: false } }, scales: { x: { ticks: { color: '#94a3b8', callback: v => formatBytes(v) }, grid: { color: '#334155' } }, y: { ticks: { color: '#94a3b8', font: { size: 10 } }, grid: { display: false } } } }
            });
        }

        async function selectRepo(pathHash, source, sessionId) {
            if (source === 'ssh') {
                const repos = state.sshScanResults[sessionId] || [];
                state.selectedRepo = repos.find(r => r.path_hash === pathHash);
                if (state.selectedRepo) state.selectedRepo._source = 'ssh';
                loadSSHServers(); // 刷新服务器仓库列表高亮
            } else {
                state.selectedRepo = state.repos.find(r => r.path_hash === pathHash);
                renderRepoList();
            }
            await renderRepoDetail(pathHash, source, sessionId);
        }

        async function renderRepoDetail(pathHash, source, sessionId) {
            const main = document.getElementById('mainContent');
            main.innerHTML = '<div class="loading"><div class="spinner"></div><span>加载中...</span></div>';

            try {
                let repo, commits, branches;
                const isRemote = source === 'ssh' && sessionId;

                if (isRemote) {
                    [commits, branches] = await Promise.all([
                        api('GET', `/api/ssh/sessions/${sessionId}/repos/${pathHash}/commits`),
                        api('GET', `/api/ssh/sessions/${sessionId}/repos/${pathHash}/branches`),
                    ]);
                    const repos = state.sshScanResults[sessionId] || [];
                    repo = repos.find(r => r.path_hash === pathHash) || {};
                } else {
                    [repo, commits, branches] = await Promise.all([
                        api('GET', `/api/repos/${pathHash}`),
                        api('GET', `/api/repos/${pathHash}/commits`),
                        api('GET', `/api/repos/${pathHash}/branches`),
                    ]);
                }

                state.tabData = { commits: commits.commits, branches: branches.branches, size: null, pathHash, repo, source, sessionId, commitPage: 1, commitsPerPage: 50 };

                const backAction = isRemote ? `loadSSHServers()` : `renderDashboard()`;
                const prefix = isRemote ? `/api/ssh/sessions/${sessionId}/repos/${pathHash}` : `/api/repos/${pathHash}`;
                const isHome = repo.repo_type === 'home';
                const actionsHtml = isRemote ? `
                    <button class="btn btn-outline btn-sm" onclick="${backAction}">返回</button>
                ` : isHome ? `
                    <button class="btn btn-warning btn-sm" onclick="runGC('${pathHash}')">🧹 GC 压缩</button>
                    <button class="btn btn-outline btn-sm" onclick="runDelete('${pathHash}')">🗑️ 删除仓库</button>
                    <button class="btn btn-outline btn-sm" onclick="${backAction}">返回</button>
                ` : `
                    <button class="btn btn-warning btn-sm" onclick="runGC('${pathHash}')">GC</button>
                    <button class="btn btn-outline btn-sm" onclick="runClean('${pathHash}')">清理</button>
                    <button class="btn btn-outline btn-sm" onclick="showMigrate('${pathHash}')">迁移</button>
                    <button class="btn btn-danger btn-sm" onclick="runDelete('${pathHash}')">删除</button>
                    <button class="btn btn-outline btn-sm" onclick="${backAction}">返回</button>
                `;

                main.innerHTML = `
                    <div class="detail-header">
                        <h2>${repo.name} ${isRemote ? '<span style="font-size:12px; color:var(--accent); vertical-align:middle;">远程</span>' : ''} ${isHome ? '<span style="font-size:12px; color:#a78bfa; vertical-align:middle;">🏠 用户目录</span>' : ''}</h2>
                        <div class="detail-path">${repo.path || ''}</div>
                        <div class="detail-stats">
                            <div class="detail-stat">大小: <span>${formatBytes(repo.total_size_bytes)}</span></div>
                            <div class="detail-stat">提交: <span>${formatNumber(repo.commit_count)}</span></div>
                            <div class="detail-stat">分支: <span>${repo.branch_count || 0}</span></div>
                            <div class="detail-stat">当前: <span>${repo.current_branch || '-'}</span></div>
                        </div>
                    </div>
                    ${isHome ? `<div style="margin:12px 0; padding:14px 18px; background:#7c3aed11; border:1px solid #7c3aed33; border-radius:8px; font-size:13px; line-height:1.8;">
                        <div style="font-weight:700; font-size:14px; margin-bottom:8px; color:#a78bfa;">⚠️ 用户目录仓库</div>
                        <div>这是 <code style="background:#7c3aed22; padding:2px 6px; border-radius:3px;">${repo.path}</code> 下的 git 仓库，通常用于管理用户配置文件（dotfiles）。</div>
                        <div style="margin-top:8px;">
                            <b>空间分析：</b>.git 目录占用 <b style="color:var(--warning);">${formatBytes(repo.total_size_bytes)}</b>，其中大部分是 objects 目录中的历史对象。
                        </div>
                        <div style="margin-top:8px;">
                            <b>推荐操作：</b>
                            <ul style="margin:4px 0 0 20px; padding:0;">
                                <li><b>GC 压缩</b>：清理历史对象和过期引用，可能释放数 GB 空间（推荐首选）</li>
                                <li><b>删除仓库</b>：移除 .git 目录，保留工作文件（仅取消版本控制）</li>
                            </ul>
                        </div>
                        <div style="margin-top:8px; color:var(--text-secondary); font-size:12px;">⚠️ GC 压缩在大仓库上可能需要较长时间，请耐心等待</div>
                    </div>` : ''}
                    <div class="actions-bar">${actionsHtml}</div>
                    <div class="tabs">
                        <button class="tab active" onclick="switchTab('commits', this)">提交历史</button>
                        <button class="tab" onclick="switchTab('branches', this)">分支</button>
                        ${isRemote ? '' : `<button class="tab" onclick="switchTab('size', this)">空间</button>`}
                        ${isRemote ? '' : `<button class="tab" onclick="switchTab('project', this)">项目详情</button>`}
                    </div>
                    <div id="tabContent">${renderCommitsTab(commits.commits, 1, 50)}</div>`;
            } catch (e) { main.innerHTML = `<div class="loading">错误: ${e.message}</div>`; }
        }

        function renderCommitsTab(commits, page, perPage) {
            if (!commits || !commits.length) return '<div style="padding: 20px; color: var(--text-secondary);">暂无提交记录</div>';
            page = page || 1; perPage = perPage || 50;
            const totalPages = Math.ceil(commits.length / perPage);
            const start = (page - 1) * perPage;
            const pageCommits = commits.slice(start, start + perPage);

            const paginationHtml = totalPages > 1 ? `
                <div style="display:flex; justify-content:space-between; align-items:center; padding:10px 0; font-size:12px; color:var(--text-secondary);">
                    <span>共 ${commits.length} 条提交，第 ${page}/${totalPages} 页</span>
                    <div style="display:flex; gap:4px;">
                        <button class="btn btn-outline btn-sm" style="padding:2px 8px;font-size:11px;" onclick="goCommitPage(1)" ${page<=1?'disabled':''}>首页</button>
                        <button class="btn btn-outline btn-sm" style="padding:2px 8px;font-size:11px;" onclick="goCommitPage(${page-1})" ${page<=1?'disabled':''}>上一页</button>
                        <button class="btn btn-outline btn-sm" style="padding:2px 8px;font-size:11px;" onclick="goCommitPage(${page+1})" ${page>=totalPages?'disabled':''}>下一页</button>
                        <button class="btn btn-outline btn-sm" style="padding:2px 8px;font-size:11px;" onclick="goCommitPage(${totalPages})" ${page>=totalPages?'disabled':''}>末页</button>
                    </div>
                </div>` : `<div style="padding:10px 0; font-size:12px; color:var(--text-secondary);">共 ${commits.length} 条提交</div>`;

            return `${paginationHtml}<table class="data-table"><thead><tr><th>哈希</th><th>作者</th><th>日期</th><th>信息</th><th>操作</th></tr></thead><tbody>${pageCommits.map(c =>
                `<tr>
                    <td><span class="commit-hash" style="cursor:pointer" onclick="showCommitDetail('${c.hash}')">${c.short_hash}</span></td>
                    <td>${c.author}</td>
                    <td>${formatDate(c.date)}</td>
                    <td style="max-width:300px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${c.message}</td>
                    <td>
                        <button class="btn btn-outline btn-sm" style="padding:2px 6px;font-size:10px" onclick="showCommitDetail('${c.hash}')">详情</button>
                        <button class="btn btn-outline btn-sm" style="padding:2px 6px;font-size:10px" onclick="revertCommit('${c.hash}')">撤销</button>
                    </td>
                </tr>`
            ).join('')}</tbody></table>${paginationHtml}`;
        }

        function goCommitPage(page) {
            state.tabData.commitPage = page;
            const content = document.getElementById('tabContent');
            content.innerHTML = renderCommitsTab(state.tabData.commits, page, state.tabData.commitsPerPage);
        }

        function renderBranchesTab(branches) {
            return `<table class="data-table"><thead><tr><th>分支</th><th>类型</th><th>提交</th><th>日期</th></tr></thead><tbody>${branches.map(b =>
                `<tr><td>${b.name} ${b.is_current ? '✓' : ''}</td><td>${b.is_remote ? '远程' : '本地'}</td><td><span class="commit-hash">${b.last_commit_hash}</span></td><td>${formatDate(b.last_commit_date)}</td></tr>`
            ).join('')}</tbody></table>`;
        }

        function renderSizeTab(size) {
            return `<div style="display: grid; grid-template-columns: 1fr 1fr; gap: 15px;">
                <div class="info-card"><h4>空间分布</h4><div style="height: 200px;"><canvas id="sizeDetailChart"></canvas></div></div>
                <div class="info-card"><h4>详细</h4><table class="data-table">
                    <tr><td>总大小</td><td><strong>${formatBytes(size.total_bytes)}</strong></td></tr>
                    <tr><td>Objects</td><td>${formatBytes(size.objects_bytes)}</td></tr>
                    <tr><td>Packfiles</td><td>${formatBytes(size.pack_bytes)}</td></tr>
                    <tr><td>Refs</td><td>${formatBytes(size.refs_bytes)}</td></tr>
                    <tr><td>Logs</td><td>${formatBytes(size.logs_bytes)}</td></tr>
                </table></div></div>`;
        }

        function switchTab(tab, btn) {
            document.querySelectorAll('.tab').forEach(t => t.classList.remove('active'));
            btn.classList.add('active');
            const content = document.getElementById('tabContent');
            if (tab === 'commits') content.innerHTML = renderCommitsTab(state.tabData.commits, state.tabData.commitPage, state.tabData.commitsPerPage);
            else if (tab === 'branches') content.innerHTML = renderBranchesTab(state.tabData.branches);
            else if (tab === 'size') { loadSizeTab(state.tabData.pathHash); }
            else if (tab === 'project') { loadProjectDetailsTab(state.tabData.pathHash); }
        }

        async function loadSizeTab(pathHash) {
            const content = document.getElementById('tabContent');
            if (state.tabData.size) {
                content.innerHTML = renderSizeTab(state.tabData.size);
                renderSizeDetailChart(state.tabData.size);
                return;
            }
            content.innerHTML = '<div class="loading"><div class="spinner"></div><span>分析空间占用中...</span></div>';
            try {
                const size = await api('GET', `/api/repos/${pathHash}/size`);
                state.tabData.size = size;
                content.innerHTML = renderSizeTab(size);
                renderSizeDetailChart(size);
            } catch (e) { content.innerHTML = `<div class="loading">错误: ${e.message}</div>`; }
        }

        async function loadProjectDetailsTab(pathHash) {
            const content = document.getElementById('tabContent');
            content.innerHTML = '<div class="loading"><div class="spinner"></div><span>分析项目中...</span></div>';
            try {
                const details = await api('GET', `/api/repos/${pathHash}/details`);
                state.tabData.projectDetails = details;
                content.innerHTML = `
                    <div class="subtabs">
                        <button class="subtab active" data-subtab="stats" onclick="switchProjectSubtab('stats', this)">统计</button>
                        <button class="subtab" data-subtab="tree" onclick="switchProjectSubtab('tree', this)">目录树</button>
                        <button class="subtab" data-subtab="readme" onclick="switchProjectSubtab('readme', this)">README</button>
                    </div>
                    <div id="projectSubtabContent"></div>`;
                switchProjectSubtab('stats', content.querySelector('.subtab'));
            } catch (e) { content.innerHTML = `<div class="loading">错误: ${e.message}</div>`; }
        }

        function switchProjectSubtab(name, btn) {
            document.querySelectorAll('.subtab').forEach(b => b.classList.remove('active'));
            if (btn) btn.classList.add('active');
            const container = document.getElementById('projectSubtabContent');
            const details = state.tabData.projectDetails;
            if (!details || !container) return;

            if (name === 'stats') {
                const langEntries = Object.entries(details.languages || {}).sort((a,b) => b[1] - a[1]);
                const totalFiles = langEntries.reduce((s, [,v]) => s + v, 0) || 1;
                const langColors = ['#3b82f6','#ef4444','#22c55e','#f59e0b','#8b5cf6','#ec4899','#14b8a6','#f97316','#06b6d4','#84cc16'];
                container.innerHTML = `
                    <div class="project-info">
                        <div class="info-card">
                            <h4>统计</h4>
                            <table class="data-table">
                                <tr><td>文件数</td><td><strong>${formatNumber(details.file_count)}</strong></td></tr>
                                <tr><td>目录数</td><td><strong>${formatNumber(details.dir_count)}</strong></td></tr>
                                <tr><td>总行数</td><td><strong>${formatNumber(details.total_lines)}</strong></td></tr>
                            </table>
                        </div>
                        <div class="info-card">
                            <h4>语言分布</h4>
                            <div class="language-bar">${langEntries.slice(0, 5).map(([lang, count], i) =>
                                `<div style="width: ${count/totalFiles*100}%; background: ${langColors[i]};"></div>`
                            ).join('')}</div>
                            <div class="language-legend">${langEntries.slice(0, 8).map(([lang, count], i) =>
                                `<div class="language-legend-item"><div class="language-dot" style="background: ${langColors[i]}"></div>${lang}: ${count}</div>`
                            ).join('')}</div>
                        </div>
                    </div>`;
            } else if (name === 'tree') {
                container.innerHTML = `<div class="info-card"><div class="file-tree">${details.file_tree || '无'}</div></div>`;
            } else if (name === 'readme') {
                let html = '<p style="color:var(--text-secondary);">无 README 文件</p>';
                if (details.readme_content) {
                    try {
                        html = DOMPurify.sanitize(marked.parse(details.readme_content));
                    } catch (e) {
                        html = '<pre>' + (details.readme_content || '').replace(/</g, '&lt;') + '</pre>';
                    }
                }
                container.innerHTML = `<div class="info-card"><div class="markdown-body">${html}</div></div>`;
            }
        }

        async function showCommitDetail(commitHash) {
            const pathHash = state.tabData.pathHash;
            try {
                const detail = await api('GET', `/api/repos/${pathHash}/commits/${commitHash}`);
                const modal = document.createElement('div');
                modal.className = 'modal-overlay';
                modal.id = 'commitDetailModal';
                modal.innerHTML = `
                    <div class="modal" style="width: 700px; max-height: 80vh; overflow-y: auto;">
                        <h3>提交详情</h3>
                        <table class="data-table" style="margin-bottom: 15px;">
                            <tr><td style="width:100px">哈希</td><td><span class="commit-hash">${detail.hash}</span></td></tr>
                            <tr><td>作者</td><td>${detail.author} &lt;${detail.author_email}&gt;</td></tr>
                            <tr><td>日期</td><td>${formatDate(detail.date)}</td></tr>
                            <tr><td>信息</td><td>${detail.message}</td></tr>
                            <tr><td>父提交</td><td>${detail.parents.map(p => `<span class="commit-hash">${p.substring(0,7)}</span>`).join(' ') || '无'}</td></tr>
                            <tr><td>Git目录</td><td style="font-family:monospace;font-size:11px">${detail.git_dir}</td></tr>
                            <tr><td>修改文件</td><td>${detail.files_count} 个文件</td></tr>
                        </table>
                        <h4 style="margin-bottom: 8px;">修改的文件</h4>
                        <table class="data-table" style="margin-bottom: 15px;">
                            <thead><tr><th style="width:60px">状态</th><th>文件路径</th></tr></thead>
                            <tbody>${detail.files_changed.map(f =>
                                `<tr><td><span style="color:${f.status==='新增'?'#22c55e':f.status==='删除'?'#ef4444':'#f59e0b'}">${f.status}</span></td><td style="font-family:monospace;font-size:11px">${f.path}</td></tr>`
                            ).join('')}</tbody>
                        </table>
                        ${detail.stat ? `<h4 style="margin-bottom: 8px;">统计</h4><pre style="background:var(--bg-primary);padding:10px;border-radius:6px;font-size:11px;overflow-x:auto">${detail.stat}</pre>` : ''}
                        <div class="form-actions">
                            <button class="btn btn-outline" onclick="document.getElementById('commitDetailModal').remove()">关闭</button>
                            <button class="btn btn-warning" onclick="revertCommit('${detail.hash}');document.getElementById('commitDetailModal').remove()">撤销此提交</button>
                            <button class="btn btn-danger" onclick="deleteCommit('${detail.hash}');document.getElementById('commitDetailModal').remove()">删除此提交</button>
                        </div>
                    </div>`;
                document.body.appendChild(modal);
            } catch (e) { showToast(e.message, 'error'); }
        }

        async function revertCommit(commitHash) {
            if (!confirm('确定撤销此提交？将创建一个新提交来反转更改。')) return;
            const pathHash = state.tabData.pathHash;
            try {
                const d = await api('POST', `/api/repos/${pathHash}/commits/${commitHash}/revert`);
                showToast(d.message, 'success');
                await selectRepo(pathHash);
            } catch (e) { showToast(e.message, 'error'); }
        }

        async function deleteCommit(commitHash) {
            if (!confirm('确定删除此提交？此操作不可恢复！')) return;
            const pathHash = state.tabData.pathHash;
            try {
                const d = await api('POST', `/api/repos/${pathHash}/commits/${commitHash}/delete?confirm=true`);
                showToast(d.message, 'success');
                await selectRepo(pathHash);
            } catch (e) { showToast(e.message, 'error'); }
        }

        function renderSizeDetailChart(size) {
            new Chart(document.getElementById('sizeDetailChart'), {
                type: 'pie',
                data: { labels: ['Objects', 'Pack', 'Refs', 'Logs', '其他'], datasets: [{ data: [size.objects_bytes, size.pack_bytes, size.refs_bytes, size.logs_bytes, size.other_bytes], backgroundColor: ['#3b82f6','#22c55e','#f59e0b','#8b5cf6','#6b7280'] }] },
                options: { responsive: true, maintainAspectRatio: false, plugins: { legend: { position: 'right', labels: { color: '#94a3b8' } } } }
            });
        }


        async function runGC(pathHash) {
            if (!confirm('确定执行 GC？')) return;
            try { const d = await api('POST', `/api/repos/${pathHash}/gc`); showToast('GC 已启动', 'success'); pollTask(d.task_id); } catch (e) { showToast(e.message, 'error'); }
        }

        async function runClean(pathHash) {
            if (!confirm('确定清理？')) return;
            try { const d = await api('POST', `/api/repos/${pathHash}/clean`); showToast('清理已启动', 'success'); pollTask(d.task_id); } catch (e) { showToast(e.message, 'error'); }
        }

        async function runDelete(pathHash) {
            if (!confirm('确定删除？不可恢复！')) return;
            try { const d = await api('POST', `/api/repos/${pathHash}/delete?confirm=true`); showToast('删除已启动', 'success'); pollTask(d.task_id, () => { loadRepos(); renderDashboard(); }); } catch (e) { showToast(e.message, 'error'); }
        }

        function showMigrate(pathHash) {
            const target = prompt('目标路径:');
            if (target) api('POST', `/api/repos/${pathHash}/migrate?target=${encodeURIComponent(target)}`).then(d => { showToast('迁移已启动', 'success'); pollTask(d.task_id); }).catch(e => showToast(e.message, 'error'));
        }

        async function pollTask(taskId, onComplete) {
            const id = setInterval(async () => {
                try {
                    const t = await api('GET', `/api/tasks/${taskId}`);
                    if (t.status === 'success') { clearInterval(id); showToast('完成', 'success'); if (onComplete) onComplete(); }
                    else if (t.status === 'error') { clearInterval(id); showToast(`失败: ${t.error}`, 'error'); }
                } catch (e) { clearInterval(id); }
            }, 1000);
        }

        async function saveBackup() {
            try { const d = await api('POST', '/api/backup/save'); showToast(`已保存 ${d.count} 个仓库`, 'success'); } catch (e) { showToast(e.message, 'error'); }
        }

        async function loadBackup() {
            try { const d = await api('POST', '/api/backup/load?refresh=true'); showToast(`已加载 ${d.count} 个仓库`, 'success'); await loadRepos(); } catch (e) { showToast(e.message, 'error'); }
        }

        function showSSHModal(host, port, username) {
            if (host) document.getElementById('sshHost').value = host;
            if (port) document.getElementById('sshPort').value = port;
            if (username) document.getElementById('sshUsername').value = username;
            document.getElementById('sshModal').style.display = 'flex';
        }
        function hideSSHModal() { document.getElementById('sshModal').style.display = 'none'; }

        function togglePasswordVis(inputId, btn) {
            const inp = document.getElementById(inputId);
            if (inp.type === 'password') { inp.type = 'text'; btn.innerHTML = '&#128064;'; }
            else { inp.type = 'password'; btn.innerHTML = '&#128065;'; }
        }

        function _sshKey(h, p, u) { return `${h}:${p}:${u}`; }

        function toggleSSHProxyFields() {
            const t = document.getElementById('sshProxyType').value;
            document.getElementById('sshProxyFields').style.display = (t === 'http' || t === 'socks5') ? 'block' : 'none';
            document.getElementById('sshJumpFields').style.display = (t === 'jump') ? 'block' : 'none';
        }

        function _readSSHProxyFromForm() {
            const t = document.getElementById('sshProxyType')?.value || '';
            const cfg = {};
            if (t === 'http' || t === 'socks5') {
                cfg.proxy_type = t;
                cfg.proxy_host = document.getElementById('sshProxyHost').value || null;
                cfg.proxy_port = parseInt(document.getElementById('sshProxyPort').value) || null;
                cfg.proxy_username = document.getElementById('sshProxyUsername').value || null;
                cfg.proxy_password = document.getElementById('sshProxyPassword').value || null;
            } else if (t === 'jump') {
                cfg.jump_host = document.getElementById('sshJumpHost').value || null;
                cfg.jump_port = parseInt(document.getElementById('sshJumpPort').value) || 22;
                cfg.jump_username = document.getElementById('sshJumpUsername').value || null;
                cfg.jump_password = document.getElementById('sshJumpPassword').value || null;
                cfg.jump_private_key_path = document.getElementById('sshJumpKeyPath').value || null;
            }
            return cfg;
        }

        async function connectSSH(server) {
            // server 为已保存配置对象时直接使用其字段（含代理/跳板机）；否则读取表单
            let body;
            if (server && typeof server === 'object') {
                body = {
                    host: server.host, port: server.port, username: server.username,
                    password: server.password || null,
                    private_key_path: server.private_key_path || null,
                    private_key_passphrase: server.private_key_passphrase || null,
                    proxy_type: server.proxy_type || null,
                    proxy_host: server.proxy_host || null,
                    proxy_port: server.proxy_port || null,
                    proxy_username: server.proxy_username || null,
                    proxy_password: server.proxy_password || null,
                    jump_host: server.jump_host || null,
                    jump_port: server.jump_port || 22,
                    jump_username: server.jump_username || null,
                    jump_password: server.jump_password || null,
                    jump_private_key_path: server.jump_private_key_path || null,
                };
            } else {
                body = {
                    host: document.getElementById('sshHost').value,
                    port: parseInt(document.getElementById('sshPort').value),
                    username: document.getElementById('sshUsername').value,
                    password: document.getElementById('sshPassword').value,
                    private_key_path: document.getElementById('sshKeyPath')?.value || null,
                    ..._readSSHProxyFromForm(),
                };
            }
            const h = body.host, p = body.port, u = body.username;
            showTerminal('connecting');
            try {
                const s = await api('POST', '/api/ssh/connect', body);
                const key = _sshKey(h, p, u);
                state.sshConnected[key] = { session_id: s.session_id, system_info: s.system_info || {} };
                // 切换终端日志到正式 session
                state._termSessionId = s.session_id;
                state.terminalLogSince[s.session_id] = state.terminalLogSince['connecting'] || 0;
                delete state.terminalLogSince['connecting'];
                pollTerminalLogs(s.session_id);
                showToast(`已连接 ${h}`, 'success');
                hideSSHModal();
                loadSSHServers();
            } catch (e) {
                // 连接失败也轮询一次日志
                setTimeout(() => pollTerminalLogs('connecting'), 500);
                let msg = e.message || '连接失败';
                if (msg.includes('No existing session')) msg = 'SSH 服务未响应，请确认目标机器已开启 SSH 服务且端口正确';
                else if (msg.includes('Error reading')) msg = 'SSH 协议握手失败，请确认目标机器运行的是标准 SSH 服务';
                else if (msg.includes('Authentication failed')) msg = '认证失败，请检查用户名和密码';
                else if (msg.includes('Connection refused')) msg = '连接被拒绝，请确认 SSH 端口正确且服务已启动';
                else if (msg.includes('timed out') || msg.includes('Timeout')) msg = '连接超时，请检查网络或防火墙设置';
                showToast(msg, 'error');
            }
        }

        async function saveSSHServer() {
            try {
                await api('POST', '/api/ssh/servers', {
                    host: document.getElementById('sshHost').value,
                    port: parseInt(document.getElementById('sshPort').value),
                    username: document.getElementById('sshUsername').value,
                    password: document.getElementById('sshPassword').value,
                    private_key_path: document.getElementById('sshKeyPath')?.value || null,
                    ..._readSSHProxyFromForm(),
                });
                showToast('服务器配置已保存', 'success');
                loadSSHServers();
            } catch (e) { showToast(e.message, 'error'); }
        }

        async function disconnectSSH(index) {
            const s = state.sshServers[index];
            if (!s) return;
            const key = _sshKey(s.host, s.port, s.username);
            const conn = state.sshConnected[key];
            if (!conn) return;
            try {
                await api('DELETE', `/api/ssh/sessions/${conn.session_id}`);
                delete state.sshConnected[key];
                delete state.sshScanResults[conn.session_id];
                state._termSessionId = null;
                showToast('已断开连接', 'success');
                loadSSHServers();
            } catch (e) { showToast(e.message, 'error'); }
        }

        async function loadSSHServers() {
            try {
                const d = await api('GET', '/api/ssh/servers');
                state.sshServers = d.servers || [];
                const el = document.getElementById('sshServerList');
                if (state.sshServers.length === 0) {
                    el.innerHTML = '<div style="font-size:11px; color:var(--text-secondary); padding:12px 0;">暂无已保存的服务器</div>';
                    return;
                }
                el.innerHTML = state.sshServers.map((s, i) => {
                    const key = _sshKey(s.host, s.port, s.username);
                    const conn = state.sshConnected[key];
                    const connected = !!conn;
                    const sys = conn?.system_info || {};
                    const scanRepos = conn ? (state.sshScanResults[conn.session_id] || []) : [];
                    return `<div style="margin-bottom:6px; border:1px solid var(--border); border-radius:6px; overflow:hidden;">
                        <!-- 服务器头部 -->
                        <div style="display:flex; align-items:center; padding:8px 10px; background:var(--bg-secondary); cursor:pointer;" onclick="toggleServerExpand(${i})">
                            <span style="width:8px; height:8px; border-radius:50%; background:${connected ? '#22c55e' : '#6b7280'}; flex-shrink:0; margin-right:8px;"></span>
                            <div style="flex:1; min-width:0;">
                                <div style="font-size:12px; font-weight:600; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;">${s.username}@${s.host}:${s.port}</div>
                                ${connected ? `<div style="font-size:10px; color:var(--text-secondary); margin-top:1px;">${sys.system_type || ''} ${sys.hostname ? '('+sys.hostname+')' : ''} ${sys.cpu_cores ? '| '+sys.cpu_cores+'核' : ''} ${sys.memory_total_mb ? '| '+(sys.memory_used_mb)+'/'+sys.memory_total_mb+'MB' : ''}</div>` : ''}
                            </div>
                            <div style="display:flex; gap:3px; flex-shrink:0; margin-left:8px;">
                                ${connected
                                    ? `<button class="btn btn-outline btn-sm" style="font-size:10px; padding:2px 6px;" onclick="event.stopPropagation(); showServerDetail(${i})">系统</button>
                                       <button class="btn btn-primary btn-sm" style="font-size:10px; padding:2px 6px;" onclick="event.stopPropagation(); startServerScan(${i})">扫描</button>
                                       <button class="btn btn-outline btn-sm" style="font-size:10px; padding:2px 6px; color:var(--danger);" onclick="event.stopPropagation(); disconnectSSH(${i})">断开</button>`
                                    : `<button class="btn btn-primary btn-sm" style="font-size:10px; padding:2px 6px;" onclick="event.stopPropagation(); connectSavedSSH(${i})">连接</button>
                                       <button class="btn btn-outline btn-sm" style="font-size:10px; padding:2px 6px; color:var(--danger);" onclick="event.stopPropagation(); deleteSSHServer(${i})">删除</button>`
                                }
                            </div>
                        </div>
                        <!-- 服务器仓库列表（已连接时展开显示） -->
                        <div id="serverRepos_${i}" style="display:${connected && scanRepos.length > 0 ? 'block' : 'none'}; max-height:300px; overflow-y:auto; padding:4px;">
                            ${scanRepos.length === 0
                                ? '<div style="font-size:10px; color:var(--text-secondary); padding:6px 8px;">点击"扫描"发现远程仓库</div>'
                                : scanRepos.map(r => `
                                    <div class="server-repo-item ${state.selectedRepo?.path_hash === r.path_hash && state.selectedRepo?._source === 'ssh' ? 'active' : ''}" onclick="selectRepo('${r.path_hash}', 'ssh', '${conn.session_id}')">
                                        <div style="font-weight:600;">${r.name}</div>
                                        <div style="color:var(--text-secondary); font-size:10px; display:flex; gap:8px;">
                                            <span>${formatBytes(r.total_size_bytes)}</span>
                                            <span>${r.commit_count} 提交</span>
                                            <span>${r.current_branch || '-'}</span>
                                        </div>
                                    </div>`).join('')}
                        </div>
                    </div>`;
                }).join('');
            } catch (e) {}
        }

        function connectSavedSSH(index) {
            const s = state.sshServers[index];
            if (!s) return;
            connectSSH(s);
        }

        async function showSettingsModal() {
            document.getElementById('settingsModal').style.display = 'flex';
            try {
                const cfg = await api('GET', '/api/config');
                document.getElementById('indexModeSelect').value = cfg.index_mode || 'standard';
            } catch (e) {}
        }

        function hideSettingsModal() { document.getElementById('settingsModal').style.display = 'none'; }

        async function saveSettings() {
            try {
                const mode = document.getElementById('indexModeSelect').value;
                await api('POST', '/api/config', { index_mode: mode });
                showToast('设置已保存', 'success');
                hideSettingsModal();
                loadRepos();
            } catch (e) { showToast(e.message, 'error'); }
        }

        function toggleServerExpand(index) {
            const el = document.getElementById(`serverRepos_${index}`);
            if (el) el.style.display = el.style.display === 'none' ? 'block' : 'none';
        }

        async function startServerScan(index) {
            const s = state.sshServers[index];
            if (!s) return;
            const key = _sshKey(s.host, s.port, s.username);
            const conn = state.sshConnected[key];
            if (!conn) return;
            showTerminal(conn.session_id);
            const path = prompt('扫描路径:', '/');
            if (!path) return;
            try {
                const d = await api('POST', `/api/ssh/sessions/${conn.session_id}/scan?search_path=${encodeURIComponent(path)}&max_depth=4`);
                state.sshScanResults[conn.session_id] = d.repos || [];
                showToast(`扫描完成，发现 ${d.total_found} 个仓库`, 'success');
                loadSSHServers();
            } catch (e) { showToast(`扫描失败: ${e.message}`, 'error'); }
        }

        function showServerDetail(index) {
            const s = state.sshServers[index];
            if (!s) return;
            const key = _sshKey(s.host, s.port, s.username);
            const conn = state.sshConnected[key];
            if (!conn) return;
            const sys = conn.system_info || {};
            const main = document.getElementById('mainContent');
            main.innerHTML = `
            <div style="padding:24px; max-width:900px;">
                <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:20px;">
                    <h2 style="margin:0;">${s.username}@${s.host}:${s.port}</h2>
                    <div style="display:flex; gap:8px;">
                        <button class="btn btn-outline btn-sm" onclick="refreshSSHInfo(${index})">刷新信息</button>
                        <button class="btn btn-primary btn-sm" onclick="startServerScan(${index})">扫描仓库</button>
                        <button class="btn btn-outline btn-sm" style="color:var(--danger);" onclick="disconnectSSH(${index})">断开连接</button>
                    </div>
                </div>
                <div style="display:grid; grid-template-columns:1fr 1fr; gap:16px;">
                    <div style="background:var(--bg-secondary); border:1px solid var(--border); border-radius:8px; padding:16px;">
                        <h4 style="margin:0 0 12px; color:var(--text-secondary); font-size:12px;">系统信息</h4>
                        <div style="display:grid; gap:8px; font-size:13px;">
                            <div><span style="color:var(--text-secondary);">操作系统:</span> <strong>${sys.system_type || '-'}</strong></div>
                            <div><span style="color:var(--text-secondary);">主机名:</span> <strong>${sys.hostname || '-'}</strong></div>
                            <div><span style="color:var(--text-secondary);">内核:</span> <strong>${sys.kernel || '-'}</strong></div>
                            <div><span style="color:var(--text-secondary);">架构:</span> <strong>${sys.arch || '-'}</strong></div>
                            <div><span style="color:var(--text-secondary);">运行时间:</span> <strong>${sys.uptime || '-'}</strong></div>
                        </div>
                    </div>
                    <div style="background:var(--bg-secondary); border:1px solid var(--border); border-radius:8px; padding:16px;">
                        <h4 style="margin:0 0 12px; color:var(--text-secondary); font-size:12px;">资源使用</h4>
                        <div style="display:grid; gap:8px; font-size:13px;">
                            <div><span style="color:var(--text-secondary);">CPU 核心:</span> <strong>${sys.cpu_cores || '-'}</strong></div>
                            <div><span style="color:var(--text-secondary);">内存:</span> <strong>${sys.memory_total_mb ? sys.memory_used_mb+'MB / '+sys.memory_total_mb+'MB ('+sys.memory_percent+'%)' : '-'}</strong></div>
                            ${sys.memory_total_mb ? `<div style="background:var(--bg-primary); border-radius:4px; height:8px; overflow:hidden;"><div style="background:${sys.memory_percent>80?'#ef4444':sys.memory_percent>60?'#f59e0b':'#22c55e'}; height:100%; width:${sys.memory_percent}%;"></div></div>` : ''}
                            <div><span style="color:var(--text-secondary);">磁盘 (/):</span> <strong>${sys.disk_used ? sys.disk_used+' / '+sys.disk_total+' ('+sys.disk_percent+')' : '-'}</strong></div>
                            ${sys.disk_percent ? `<div style="background:var(--bg-primary); border-radius:4px; height:8px; overflow:hidden;"><div style="background:${parseInt(sys.disk_percent)>80?'#ef4444':parseInt(sys.disk_percent)>60?'#f59e0b':'#22c55e'}; height:100%; width:${parseInt(sys.disk_percent)}%;"></div></div>` : ''}
                        </div>
                    </div>
                </div>
            </div>`;
        }

        async function refreshSSHInfo(index) {
            const s = state.sshServers[index];
            if (!s) return;
            const key = _sshKey(s.host, s.port, s.username);
            const conn = state.sshConnected[key];
            if (!conn) return;
            try {
                const d = await api('GET', `/api/ssh/sessions/${conn.session_id}/info`);
                state.sshConnected[key].system_info = d.system_info;
                showToast('信息已刷新', 'success');
                showServerDetail(index);
                loadSSHServers();
            } catch (e) { showToast(e.message, 'error'); }
        }

        async function deleteSSHServer(index) {
            const s = state.sshServers[index];
            if (!s) return;
            try {
                await api('DELETE', `/api/ssh/servers/${encodeURIComponent(s.name)}`);
                showToast('已删除', 'success');
                loadSSHServers();
            } catch (e) { showToast(e.message, 'error'); }
        }

        function showToast(msg, type = 'info') {
            const t = document.createElement('div');
            t.className = `toast ${type}`;
            t.textContent = msg;
            document.body.appendChild(t);
            setTimeout(() => t.remove(), 3000);
        }

        loadDrives();
        // 加载活跃 SSH 会话并同步到已保存服务器
        async function loadActiveSSHSessions() {
            try {
                const d = await api('GET', '/api/ssh/sessions');
                for (const sess of (d.sessions || [])) {
                    const cfg = sess.config || {};
                    const key = _sshKey(cfg.host, cfg.port, cfg.username);
                    state.sshConnected[key] = { session_id: sess.session_id, system_info: sess.system_info || {} };
                }
            } catch (e) {}
            loadSSHServers();
        }
        loadActiveSSHSessions();
        // 自动加载已有的仓库数据
        setTimeout(async () => {
            const data = await api('GET', '/api/system/summary');
            if (data.total_repos > 0) {
                await loadRepos();
            }
        }, 500);
        // 定时健康检查，保持后端连接状态显示实时
        setInterval(async () => {
            try { await fetch('/api/system/summary'); setBackendStatus('online'); }
            catch (e) { setBackendStatus('offline'); }
        }, 10000);
    </script>
</body>
</html>"""
