"""SQLite 仓库索引模块

提供「扫一次入库、之后秒搜」的本地索引能力。
支持两种模式：
- standard：标准索引（B-Tree 索引 + LIKE 模糊搜索），默认模式。
- fts5：标准索引 + FTS5 全文搜索虚表，搜索更快、支持分词。

设计要点：
- path_hash 作为主键，与内存 RepoInfo 一致。
- replace_all 在单事务内 DELETE + INSERT，对应现有「扫描完成后原子替换」语义。
- 线程安全：每次操作使用独立连接（check_same_thread=False 由 _connect 控制），用锁串行化写操作。
- 索引写失败不抛出到扫描主流程（由调用方决定是否吞异常），但内部记录异常信息。
"""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Optional

# 与 RepoInfo.to_dict() 对应的列顺序（path_hash 为主键）
_COLUMNS = [
    "path_hash",
    "path",
    "name",
    "branch_count",
    "commit_count",
    "total_size_bytes",
    "objects_size_bytes",
    "pack_size_bytes",
    "last_commit_date",
    "last_commit_message",
    "last_commit_author",
    "current_branch",
    "is_bare",
    "remote_url",
    "repo_type",
    "is_empty",
]

# 允许的排序字段映射，防止 SQL 注入
_SORT_MAP = {
    "size": "total_size_bytes DESC",
    "commits": "commit_count DESC",
    "name": "name COLLATE NOCASE ASC",
    "date": "last_commit_date DESC",
}


class RepoIndex:
    """SQLite 仓库索引"""

    def __init__(self, db_path: Path, mode: str = "standard"):
        """初始化索引

        Args:
            db_path: 数据库文件路径
            mode: 索引模式，"standard" 或 "fts5"
        """
        self.db_path = Path(db_path)
        self.mode = mode if mode in ("standard", "fts5") else "standard"
        self._lock = threading.Lock()
        self._fts_available = False

    def _connect(self) -> sqlite3.Connection:
        """创建数据库连接"""
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def init_db(self) -> None:
        """初始化数据库表与索引"""
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS repos (
                        path_hash TEXT PRIMARY KEY,
                        path TEXT,
                        name TEXT,
                        branch_count INTEGER DEFAULT 0,
                        commit_count INTEGER DEFAULT 0,
                        total_size_bytes INTEGER DEFAULT 0,
                        objects_size_bytes INTEGER DEFAULT 0,
                        pack_size_bytes INTEGER DEFAULT 0,
                        last_commit_date TEXT,
                        last_commit_message TEXT,
                        last_commit_author TEXT,
                        current_branch TEXT,
                        is_bare INTEGER DEFAULT 0,
                        remote_url TEXT,
                        repo_type TEXT DEFAULT 'project',
                        is_empty INTEGER DEFAULT 0
                    )
                    """
                )
                for col in ("repo_type", "is_empty", "total_size_bytes", "commit_count", "last_commit_date", "name"):
                    conn.execute(f"CREATE INDEX IF NOT EXISTS idx_repos_{col} ON repos({col})")

                if self.mode == "fts5":
                    self._init_fts(conn)

                conn.commit()
            finally:
                conn.close()

    def _init_fts(self, conn: sqlite3.Connection) -> None:
        """初始化 FTS5 全文搜索虚表（仅 fts5 模式）"""
        try:
            conn.execute(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS repos_fts USING fts5(
                    path_hash UNINDEXED,
                    name,
                    path,
                    last_commit_message,
                    content='repos',
                    content_rowid='rowid'
                )
                """
            )
            # 触发器同步 repos -> repos_fts
            conn.execute(
                """
                CREATE TRIGGER IF NOT EXISTS repos_ai AFTER INSERT ON repos BEGIN
                    INSERT INTO repos_fts(rowid, path_hash, name, path, last_commit_message)
                    VALUES (new.rowid, new.path_hash, new.name, new.path, new.last_commit_message);
                END
                """
            )
            conn.execute(
                """
                CREATE TRIGGER IF NOT EXISTS repos_ad AFTER DELETE ON repos BEGIN
                    INSERT INTO repos_fts(repos_fts, rowid, path_hash, name, path, last_commit_message)
                    VALUES ('delete', old.rowid, old.path_hash, old.name, old.path, old.last_commit_message);
                END
                """
            )
            conn.execute(
                """
                CREATE TRIGGER IF NOT EXISTS repos_au AFTER UPDATE ON repos BEGIN
                    INSERT INTO repos_fts(repos_fts, rowid, path_hash, name, path, last_commit_message)
                    VALUES ('delete', old.rowid, old.path_hash, old.name, old.path, old.last_commit_message);
                    INSERT INTO repos_fts(rowid, path_hash, name, path, last_commit_message)
                    VALUES (new.rowid, new.path_hash, new.name, new.path, new.last_commit_message);
                END
                """
            )
            self._fts_available = True
        except sqlite3.OperationalError:
            # 当前 SQLite 不支持 FTS5，回退到标准模式
            self._fts_available = False
            self.mode = "standard"

    @staticmethod
    def _row_from_dict(d: dict) -> tuple:
        """将 RepoInfo.to_dict() 转换为插入行（布尔转 0/1）"""
        return (
            d.get("path_hash"),
            d.get("path"),
            d.get("name"),
            int(d.get("branch_count", 0) or 0),
            int(d.get("commit_count", 0) or 0),
            int(d.get("total_size_bytes", 0) or 0),
            int(d.get("objects_size_bytes", 0) or 0),
            int(d.get("pack_size_bytes", 0) or 0),
            d.get("last_commit_date"),
            d.get("last_commit_message"),
            d.get("last_commit_author"),
            d.get("current_branch"),
            1 if d.get("is_bare") else 0,
            d.get("remote_url"),
            d.get("repo_type", "project"),
            1 if d.get("is_empty") else 0,
        )

    @staticmethod
    def _dict_from_row(row: sqlite3.Row) -> dict:
        """将数据库行转换为 dict（0/1 转布尔）"""
        d = dict(row)
        d["is_bare"] = bool(d.get("is_bare"))
        d["is_empty"] = bool(d.get("is_empty"))
        return d

    def replace_all(self, repos: list) -> None:
        """原子替换全部仓库索引

        Args:
            repos: RepoInfo 列表（需有 to_dict 方法）
        """
        placeholders = ",".join("?" * len(_COLUMNS))
        sql = f"INSERT OR REPLACE INTO repos ({','.join(_COLUMNS)}) VALUES ({placeholders})"
        rows = [self._row_from_dict(r.to_dict()) for r in repos]
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN")
                conn.execute("DELETE FROM repos")
                conn.executemany(sql, rows)
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def upsert(self, repo) -> None:
        """插入或更新单个仓库

        Args:
            repo: RepoInfo（需有 to_dict 方法）
        """
        placeholders = ",".join("?" * len(_COLUMNS))
        sql = f"INSERT OR REPLACE INTO repos ({','.join(_COLUMNS)}) VALUES ({placeholders})"
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(sql, self._row_from_dict(repo.to_dict()))
                conn.commit()
            finally:
                conn.close()

    def delete(self, path_hash: str) -> None:
        """从索引删除单个仓库

        Args:
            path_hash: 仓库路径哈希
        """
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("DELETE FROM repos WHERE path_hash = ?", (path_hash,))
                conn.commit()
            finally:
                conn.close()

    def query(
        self,
        sort_by: str = "size",
        hide_empty: bool = True,
        q: str = "",
        repo_type: Optional[str] = None,
        limit: int = 200,
        offset: int = 0,
    ) -> tuple[list[dict], int]:
        """查询仓库（服务端搜索/筛选/排序/分页）

        Args:
            sort_by: 排序字段 size|commits|name|date
            hide_empty: 是否隐藏空仓库
            q: 搜索关键字（standard 模式 LIKE，fts5 模式全文）
            repo_type: 仓库类型过滤
            limit: 返回数量
            offset: 偏移量

        Returns:
            (仓库 dict 列表, 总数)
        """
        order = _SORT_MAP.get(sort_by, _SORT_MAP["size"])
        where = []
        params: list = []

        if hide_empty:
            where.append("is_empty = 0")
        if repo_type:
            where.append("repo_type = ?")
            params.append(repo_type)

        use_fts = bool(q) and self.mode == "fts5" and self._fts_available

        conn = self._connect()
        try:
            if use_fts:
                base = "FROM repos r JOIN repos_fts f ON r.rowid = f.rowid WHERE repos_fts MATCH ?"
                fts_params = [self._fts_query(q)]
                extra = ""
                if where:
                    extra = " AND " + " AND ".join(w.replace("is_empty", "r.is_empty").replace("repo_type", "r.repo_type") for w in where)
                count_sql = f"SELECT COUNT(*) AS c {base}{extra}"
                total = conn.execute(count_sql, fts_params + params).fetchone()["c"]
                data_sql = f"SELECT r.* {base}{extra} ORDER BY r.{order} LIMIT ? OFFSET ?"
                rows = conn.execute(data_sql, fts_params + params + [limit, offset]).fetchall()
            else:
                if q:
                    where.append("(name LIKE ? OR path LIKE ?)")
                    like = f"%{q}%"
                    params.extend([like, like])
                where_sql = (" WHERE " + " AND ".join(where)) if where else ""
                total = conn.execute(f"SELECT COUNT(*) AS c FROM repos{where_sql}", params).fetchone()["c"]
                data_sql = f"SELECT * FROM repos{where_sql} ORDER BY {order} LIMIT ? OFFSET ?"
                rows = conn.execute(data_sql, params + [limit, offset]).fetchall()

            return [self._dict_from_row(r) for r in rows], total
        finally:
            conn.close()

    @staticmethod
    def _fts_query(q: str) -> str:
        """构造 FTS5 查询字符串（前缀匹配，转义特殊字符）"""
        tokens = [t for t in q.replace('"', " ").split() if t]
        if not tokens:
            return '""'
        return " ".join(f'"{t}"*' for t in tokens)

    def count(self, hide_empty: bool = True) -> int:
        """统计仓库数量"""
        conn = self._connect()
        try:
            where = " WHERE is_empty = 0" if hide_empty else ""
            return conn.execute(f"SELECT COUNT(*) AS c FROM repos{where}").fetchone()["c"]
        finally:
            conn.close()

    def load_all(self) -> list[dict]:
        """加载全部仓库 dict（启动时回填内存用）"""
        conn = self._connect()
        try:
            rows = conn.execute("SELECT * FROM repos").fetchall()
            return [self._dict_from_row(r) for r in rows]
        finally:
            conn.close()

    def is_empty_db(self) -> bool:
        """判断索引数据库是否为空"""
        conn = self._connect()
        try:
            return conn.execute("SELECT COUNT(*) AS c FROM repos").fetchone()["c"] == 0
        except sqlite3.OperationalError:
            return True
        finally:
            conn.close()

    def import_json(self, repos_data: list[dict]) -> None:
        """从 JSON 列表导入（一次性迁移）

        Args:
            repos_data: RepoInfo.to_dict() 字典列表
        """
        placeholders = ",".join("?" * len(_COLUMNS))
        sql = f"INSERT OR REPLACE INTO repos ({','.join(_COLUMNS)}) VALUES ({placeholders})"
        rows = [self._row_from_dict(d) for d in repos_data]
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN")
                conn.executemany(sql, rows)
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def export_json(self) -> list[dict]:
        """导出全部仓库为 JSON 列表"""
        return self.load_all()

    def set_mode(self, mode: str) -> None:
        """切换索引模式并重建 FTS（standard <-> fts5）

        Args:
            mode: "standard" 或 "fts5"
        """
        new_mode = mode if mode in ("standard", "fts5") else "standard"
        with self._lock:
            conn = self._connect()
            try:
                if new_mode == "fts5":
                    self.mode = "fts5"
                    self._init_fts(conn)
                    if self._fts_available:
                        # 重建外部内容 FTS5 索引（官方推荐方式）
                        conn.execute("INSERT INTO repos_fts(repos_fts) VALUES('rebuild')")
                else:
                    # 切回标准模式：删除触发器与虚表
                    for trig in ("repos_ai", "repos_ad", "repos_au"):
                        conn.execute(f"DROP TRIGGER IF EXISTS {trig}")
                    conn.execute("DROP TABLE IF EXISTS repos_fts")
                    self.mode = "standard"
                    self._fts_available = False
                conn.commit()
            finally:
                conn.close()
