# 更新日志 (CHANGELOG)

本项目所有重要变更都会记录在此文件中。

版本号遵循[语义化版本](https://semver.org/lang/zh-CN/)规范。

## [v2.1.0] - 2026-05-30 17:00
**版本代号**: 索引与代理增强版
**文档总数**: 4

### 🆕 新增功能

#### 空仓库过滤 ⭐
- **功能**: 自动识别 `git init` 后从未提交的空仓库（0 提交且 0 分支），默认隐藏，避免「我的文档」「文档」等误识别条目干扰，提供「显示空仓库」开关随时查看。
- **位置**: 仓库扫描与列表展示
- **文档**: [空仓库过滤功能说明](docs/feature/空仓库过滤功能说明.md)
- **文件**: `src/git_visual/models/schemas.py` `src/git_visual/scanner/local.py` `src/git_visual/web/app.py`

#### SSH 代理支持 ⭐
- **功能**: SSH 远程连接新增 HTTP / SOCKS5 代理与跳板机（ProxyJump）支持，可穿透受限网络管理远程仓库，配置可随服务器一并保存。
- **位置**: SSH 连接管理
- **文档**: [SSH 代理功能说明](docs/feature/SSH代理功能说明.md)
- **文件**: `src/git_visual/models/schemas.py` `src/git_visual/ssh/connection.py` `src/git_visual/web/app.py`

#### 项目详情子标签页与 Markdown 渲染 ⭐
- **功能**: 项目详情拆分为「统计」「目录树」「README」三个子标签，README 以 Markdown 渲染（标题/列表/代码块/表格），并经 DOMPurify 防 XSS。
- **位置**: 项目详情面板
- **文档**: [项目详情子标签页功能说明](docs/feature/项目详情子标签页功能说明.md)
- **文件**: `src/git_visual/web/app.py`

#### SQLite 本地索引 ⭐
- **功能**: 扫描结果写入本地 SQLite 索引（`~/.git-visual-manager/index.db`），重启秒级加载、服务端搜索/筛选/排序/分页，突破前端 200 条限制。支持标准索引与 FTS5 全文搜索两种模式，作为可配置项，默认标准索引。
- **位置**: 仓库索引与搜索
- **文档**: [SQLite 索引功能说明](docs/feature/SQLite索引功能说明.md)
- **文件**: `src/git_visual/storage/index.py` `src/git_visual/web/app.py`

### 📚 文档更新
- [空仓库过滤功能说明](docs/feature/空仓库过滤功能说明.md) ⭐
- [SSH 代理功能说明](docs/feature/SSH代理功能说明.md) ⭐
- [项目详情子标签页功能说明](docs/feature/项目详情子标签页功能说明.md) ⭐
- [SQLite 索引功能说明](docs/feature/SQLite索引功能说明.md) ⭐

### 🔧 依赖变更
- 新增 `python-socks>=2.4.0`（HTTP/SOCKS5 代理支持）

---
