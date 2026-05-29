# Git Visual Manager - Git 仓库可视化管理工具

<div align="center">

![Git Visual Manager](https://img.shields.io/badge/version-v2.0.0-blue?style=for-the-badge)
![Python](https://img.shields.io/badge/Python-3.10+-yellow?style=for-the-badge&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.111+-green?style=for-the-badge&logo=fastapi&logoColor=white)
![License](https://img.shields.io/badge/License-MIT-red?style=for-the-badge)

**一站式 Git 仓库可视化管理解决方案**

[功能特性](#功能特性) • [快速开始](#快速开始) • [桌面版](#桌面版) • [截图展示](#截图展示) • [API 文档](#api-文档) • [开发指南](#开发指南)

</div>

---

## 功能特性

### 核心功能

- **本地仓库扫描** - 自动扫描指定磁盘的所有 Git 仓库，支持多线程并发
- **仓库可视化** - 直观展示仓库大小、提交数、分支数、最后提交时间等信息
- **资源占用分析** - 深入分析 `.git` 目录的 Objects/Pack/Refs/Logs 等详细占用
- **智能分类** - 自动区分「项目仓库」和「用户目录仓库」，分组展示
- **一键 GC** - 远程/本地仓库一键执行 `git gc` 压缩，释放磁盘空间
- **批量管理** - 支持批量清理、批量导出仓库信息

### 高级功能

- **SSH 远程管理** - 通过 SSH 连接远程服务器，管理远程 Git 仓库
- **分支管理** - 查看、创建、删除分支，查看分支详情
- **提交历史** - 可视化查看提交记录，支持分页浏览
- **项目分析** - 分析项目结构、语言占比、文件类型统计
- **数据备份** - 自动备份仓库列表，支持导入导出

### 桌面版特性

- **独立运行** - 无需浏览器，双击 exe 直接弹出桌面窗口
- **轻量级** - 仅 37MB，使用系统 WebView，资源占用低
- **跨平台** - 支持 Windows/macOS/Linux（需分别打包）

---

## 快速开始

### 方式一：桌面版（推荐）

1. 从 [Releases](https://github.com/icysaintdx/gitmanager/releases) 下载 `Git仓库管理器.exe`
2. 双击运行，自动打开桌面窗口
3. 点击「扫描」开始发现本地 Git 仓库

### 方式二：命令行版

```bash
# 下载项目
git clone https://github.com/icysaintdx/gitmanager.git
cd gitmanager

# 安装依赖
pip install -r requirements.txt

# 启动服务
python -m git_visual --port 8900

# 浏览器访问 http://localhost:8900
```

### 方式三：从源码打包

```bash
# 安装打包工具
pip install pyinstaller pywebview

# 打包桌面版
build_desktop.bat

# 打包命令行版
build.bat
```

---

## 桌面版

### 打包后的文件

| 文件 | 大小 | 说明 |
|------|------|------|
| `Git仓库管理器.exe` | ~37 MB | 桌面版，双击直接弹出窗口 |
| `git-visual-manager.exe` | ~35 MB | 命令行版，启动 Web 服务器 |

### 桌面版优势

- 无需安装 Python 环境
- 无需浏览器，独立窗口运行
- 关闭窗口自动退出
- 支持局域网访问

---

## 截图展示

### 主界面 - 仪表盘

![仪表盘](screenshots/dashboard.png)

*展示仓库总数、磁盘占用、提交统计等关键指标*

### 扫描进度

![扫描进度](screenshots/scan-progress.png)

*实时显示扫描进度，已发现仓库数和当前路径*

### 仓库详情

![仓库详情](screenshots/repo-detail.png)

*深入查看单个仓库的详细信息，包括分支、提交历史、大小分析*

### 提交历史

![提交历史](screenshots/commit-history.png)

*查看完整提交历史，支持分页浏览*

### 提交详情

![提交详情](screenshots/commit-detail.png)

*查看单个提交的详细信息，包括修改文件和统计*

### SSH 远程管理

![SSH 远程](screenshots/ssh-remote.png)

*通过 SSH 连接远程服务器，管理远程 Git 仓库*

---

## 项目结构

```
git-visual-manager/
├── src/
│   └── git_visual/
│       ├── __init__.py
│       ├── __main__.py          # 命令行入口
│       ├── main.py              # 主程序逻辑
│       ├── desktop.py           # 桌面版入口
│       ├── models/
│       │   └── schemas.py       # 数据模型定义
│       ├── scanner/
│       │   ├── local.py         # 本地仓库扫描器
│       │   └── project.py       # 项目分析器
│       ├── executor/
│       │   ├── local.py         # 本地 Git 命令执行
│       │   └── remote.py        # 远程 Git 命令执行
│       ├── ssh/
│       │   ├── connection.py    # SSH 连接管理
│       │   ├── adaptive.py      # 自适应系统检测
│       │   └── command_lib.py   # SSH 命令库
│       ├── utils/
│       │   └── disk.py          # 磁盘工具函数
│       └── web/
│           └── app.py           # FastAPI Web 应用（含嵌入式前端）
├── launcher.py                  # 命令行版打包入口
├── launcher_desktop.py          # 桌面版打包入口
├── build.bat                    # 命令行版打包脚本
├── build_desktop.bat            # 桌面版打包脚本
├── requirements.txt             # Python 依赖
├── pyproject.toml               # 项目配置
└── README.md                    # 项目文档
```

---

## API 文档

启动服务后访问 `http://localhost:8900/docs` 查看完整的 Swagger API 文档。

### 主要 API 端点

| 端点 | 方法 | 说明 |
|------|------|------|
| `/api/scan/start` | GET | 启动仓库扫描 |
| `/api/repos` | GET | 获取所有仓库列表 |
| `/api/repos/{hash}` | GET | 获取仓库详情 |
| `/api/repos/{hash}/gc` | POST | 执行 GC 压缩 |
| `/api/repos/{hash}/branches` | GET | 获取分支列表 |
| `/api/repos/{hash}/commits` | GET | 获取提交历史 |
| `/api/repos/{hash}/size` | GET | 获取大小分析 |
| `/api/ssh/connect` | POST | 建立 SSH 连接 |
| `/api/ssh/{session}/scan` | GET | 扫描远程仓库 |

---

## 开发指南

### 环境要求

- Python 3.10+
- Git（系统已安装）
- Windows 10+ / macOS 12+ / Ubuntu 20.04+

### 安装开发依赖

```bash
# 克隆项目
git clone https://github.com/icysaintdx/gitmanager.git
cd gitmanager

# 创建虚拟环境
python -m venv venv
source venv/bin/activate  # Linux/macOS
venv\Scripts\activate     # Windows

# 安装依赖
pip install -r requirements.txt
pip install pywebview      # 桌面版依赖
pip install pyinstaller    # 打包依赖
```

### 运行开发模式

```bash
# 命令行版（带热重载）
python -m git_visual --port 8900 --reload

# 桌面版
python -m git_visual.desktop
```

### 打包发布

```bash
# 打包桌面版
build_desktop.bat

# 打包命令行版
build.bat

# 输出文件在 dist/ 目录
```

---

## 配置说明

### 环境变量

创建 `.env` 文件：

```env
# 服务配置
GIT_VISUAL_HOST=0.0.0.0
GIT_VISUAL_PORT=8900

# 扫描配置
GIT_VISUAL_SCAN_DEPTH=5
GIT_VISUAL_SCAN_WORKERS=4

# 备份配置
GIT_VISUAL_BACKUP_DIR=~/.git-visual-manager
```

### 命令行参数

```bash
python -m git_visual [OPTIONS]

选项:
  --host TEXT        监听地址 (默认: 0.0.0.0)
  --port INTEGER     监听端口 (默认: 8900)
  --reload           启用热重载 (开发模式)
  --log-level TEXT   日志级别: debug/info/warning/error
```

---

## 常见问题

### Q: 扫描不到某些仓库？

A: 检查扫描深度设置，默认深度为 5 层。如果仓库嵌套较深，可增加深度。

### Q: 如何管理远程服务器的仓库？

A: 使用「SSH 远程管理」功能，输入服务器地址、端口、用户名和密码/密钥即可连接。

### Q: 桌面版无法启动？

A: 确保系统已安装 WebView2 Runtime（Windows 10+ 通常已预装）。

### GC 压缩能释放多少空间？

A: 取决于仓库的松散对象数量，通常可释放 20%-60% 的空间。

---

## 技术栈

- **后端**: Python 3.10+ / FastAPI / Uvicorn
- **前端**: 嵌入式 HTML/CSS/JavaScript SPA
- **桌面**: PyWebView（系统 WebView）
- **打包**: PyInstaller
- **SSH**: Paramiko

---

## 许可证

本项目采用 [MIT License](LICENSE) 开源许可证。

---

## 贡献指南

欢迎提交 Issue 和 Pull Request！

1. Fork 本仓库
2. 创建功能分支 (`git checkout -b feature/AmazingFeature`)
3. 提交更改 (`git commit -m 'feat: Add AmazingFeature'`)
4. 推送到分支 (`git push origin feature/AmazingFeature`)
5. 创建 Pull Request

---

## 联系方式

- GitHub: [@icysaintdx](https://github.com/icysaintdx)
- 项目地址: [gitmanager](https://github.com/icysaintdx/gitmanager)

---

<div align="center">

**如果觉得有用，请给个 Star 支持一下！**

[![Star History Chart](https://api.star-history.com/svg?repos=icysaintdx/gitmanager&type=Date)](https://star-history.com/#icysaintdx/gitmanager&Date)

</div>
