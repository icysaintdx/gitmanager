# SQLite 索引功能说明

## 标题
SQLite 索引功能说明

## 日期
2026-05-30 17:00

## 责任人
AI 辅助开发

## 背景 / 问题描述
原版本扫描结果仅保存在内存与 JSON 备份中，每次启动需重新读取 JSON 回填，且前端搜索/筛选/排序在客户端进行，最多仅处理 200 条，大规模仓库场景下无法快速检索、突破不了前端条数限制。用户希望参考「扫一次入库、之后秒搜」的思路，做本地轻量索引。经评估不集成 CodeGraph（Node.js 技术栈不兼容），改用 Python + SQLite 自研。

## 解决方案
- 新建 `src/git_visual/storage/index.py` 的 `RepoIndex` 类，封装 `~/.git-visual-manager/index.db`。
  - `repos` 表：列对应 `RepoInfo.to_dict()` 全字段，`path_hash` 为主键；在 `repo_type`、`is_empty`、`total_size_bytes`、`commit_count`、`last_commit_date`、`name` 上建索引。
  - 可选 FTS5 虚表 `repos_fts(name, path, last_commit_message)`，通过触发器与主表同步；仅当配置开启 FTS5 时创建。
- 提供两种索引模式：标准索引（`standard`，LIKE 模糊匹配）与全文搜索（`fts5`，MATCH 前缀匹配），作为可配置项存于 `~/.git-visual-manager/config.json`，**默认 `standard`**。
- 方法包含 `init_db`、`replace_all`（事务内 DELETE+INSERT 原子替换）、`upsert`、`delete`、`query`（服务端排序/筛选/搜索/分页）、`count`、`load_all`（启动回填）、`import_json`/`export_json`（与 JSON 互通迁移）、`set_mode`（切换模式并重建索引）。
- `app.py` 接入：模块级单例 `INDEX`，启动 `init_db` 后优先 `load_all` 回填内存（为空则迁移 JSON）；全量扫描后 `replace_all`，增量扫描 `upsert`，删除仓库 `delete`；`/api/repos` 在索引可用时走 `INDEX.query` 服务端检索（新增 `q` 参数），突破前端 200 条限制；新增 `GET/POST /api/config` 读写并切换索引模式。

## 代码示例
```python
# storage/index.py — FTS5 索引重建（外部内容表官方命令）
if self.mode == "fts5" and self._fts_available:
    conn.execute("INSERT INTO repos_fts(repos_fts) VALUES('rebuild')")
```

```python
# web/app.py — /api/repos 服务端检索
if not INDEX.is_empty_db():
    items, total = INDEX.query(sort_by=sort_by, hide_empty=hide_empty,
                               q=q, repo_type=repo_type, limit=limit, offset=offset)
    return {"repos": items, "total": total}
```

## 测试结果
- 验证步骤：扫描后检查 `~/.git-visual-manager/index.db` 生成；重启服务观察加载；搜索框输入关键字；设置中切换 FTS5。
- 预期结果：索引生成、重启秒级加载、服务端搜索可命中第 200 条之后的仓库、FTS5 切换后全文搜索生效。
- 实际结果：通过。标准查询、`hide_empty`、模糊搜索、FTS5 按名称/路径/提交信息搜索、两方向模式切换、删除均验证正常。修复了 `set_mode` 切换 FTS5 时使用官方 `'rebuild'` 命令避免外部内容表索引损坏的问题。

## 相关文件
- `src/git_visual/storage/index.py`
- `src/git_visual/storage/__init__.py`
- `src/git_visual/web/app.py`

## 版本信息
- 版本号：v2.1.0
- 版本代号：索引与代理增强版
- 发布状态：已发布
