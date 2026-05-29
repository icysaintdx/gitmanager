"""项目详情分析器"""

import os
from collections import Counter
from pathlib import Path
from typing import Optional

from ..models.schemas import ProjectDetails, now_iso


# 语言映射（文件扩展名 -> 语言）
LANGUAGE_MAP = {
    # Python
    '.py': 'Python', '.pyw': 'Python', '.pyi': 'Python',
    # JavaScript/TypeScript
    '.js': 'JavaScript', '.jsx': 'JavaScript', '.mjs': 'JavaScript',
    '.ts': 'TypeScript', '.tsx': 'TypeScript',
    # Java
    '.java': 'Java', '.kt': 'Kotlin', '.kts': 'Kotlin',
    # C/C++
    '.c': 'C', '.h': 'C', '.cpp': 'C++', '.cxx': 'C++', '.hpp': 'C++',
    # Go
    '.go': 'Go',
    # Rust
    '.rs': 'Rust',
    # Web
    '.html': 'HTML', '.htm': 'HTML', '.css': 'CSS', '.scss': 'SCSS', '.less': 'LESS',
    # Shell
    '.sh': 'Shell', '.bash': 'Shell', '.zsh': 'Shell',
    # Config
    '.json': 'JSON', '.yaml': 'YAML', '.yml': 'YAML', '.toml': 'TOML', '.ini': 'INI',
    # Documentation
    '.md': 'Markdown', '.rst': 'reStructuredText', '.txt': 'Text',
    # Other
    '.xml': 'XML', '.svg': 'SVG', '.sql': 'SQL', '.rb': 'Ruby',
    '.php': 'PHP', '.swift': 'Swift', '.dart': 'Dart', '.lua': 'Lua',
    '.r': 'R', '.R': 'R', '.scala': 'Scala', '.groovy': 'Groovy',
}

# 二进制文件扩展名（跳过行数统计）
BINARY_EXTENSIONS = {
    '.png', '.jpg', '.jpeg', '.gif', '.bmp', '.ico', '.svg',
    '.mp3', '.mp4', '.avi', '.mov', '.wav', '.flv',
    '.zip', '.tar', '.gz', '.rar', '.7z',
    '.exe', '.dll', '.so', '.dylib',
    '.pdf', '.doc', '.docx', '.xls', '.xlsx',
    '.pyc', '.pyo', '.class', '.o', '.obj',
}

# 忽略的目录
IGNORE_DIRS = {
    '.git', 'node_modules', '__pycache__', '.venv', 'venv', 'env',
    '.idea', '.vscode', '.vs', 'dist', 'build', 'target', 'out',
    '.cache', '.tmp', 'tmp', 'vendor', '.next', '.nuxt',
}


class ProjectAnalyzer:
    """项目详情分析器"""

    def __init__(self, max_depth: int = 4, max_files: int = 1000):
        """初始化分析器

        Args:
            max_depth: 目录树最大深度
            max_files: 最大文件数限制
        """
        self._max_depth = max_depth
        self._max_files = max_files

    def analyze(self, repo_path: str) -> ProjectDetails:
        """分析项目详情

        Args:
            repo_path: 项目路径

        Returns:
            项目详情
        """
        path_hash = self._generate_hash(repo_path)

        details = ProjectDetails(
            path_hash=path_hash,
            last_scan=now_iso(),
        )

        try:
            # 统计文件和目录
            file_count, dir_count, total_lines, languages = self._count_files(repo_path)
            details.file_count = file_count
            details.dir_count = dir_count
            details.total_lines = total_lines
            details.languages = languages

            # 生成目录树
            details.file_tree = self._generate_tree(repo_path)

            # 读取 README
            details.readme_content = self._read_readme(repo_path)

        except Exception as e:
            print(f"分析项目失败: {e}")

        return details

    def _count_files(self, root: str) -> tuple[int, int, int, dict]:
        """统计文件信息

        Args:
            root: 根目录

        Returns:
            (文件数, 目录数, 总行数, 语言统计)
        """
        file_count = 0
        dir_count = 0
        total_lines = 0
        languages = Counter()
        processed_files = 0

        for dirpath, dirnames, filenames in os.walk(root, topdown=True):
            # 跳过忽略的目录
            dirnames[:] = [d for d in dirnames if d not in IGNORE_DIRS and not d.startswith('.')]
            dir_count += len(dirnames)

            for filename in filenames:
                if processed_files >= self._max_files:
                    break

                filepath = os.path.join(dirpath, filename)
                ext = Path(filename).suffix.lower()

                file_count += 1
                processed_files += 1

                # 语言统计
                if ext in LANGUAGE_MAP:
                    lang = LANGUAGE_MAP[ext]
                    languages[lang] += 1

                # 行数统计（跳过二进制文件）
                if ext not in BINARY_EXTENSIONS:
                    lines = self._count_lines(filepath)
                    total_lines += lines

        return file_count, dir_count, total_lines, dict(languages)

    def _count_lines(self, filepath: str) -> int:
        """统计文件行数

        Args:
            filepath: 文件路径

        Returns:
            行数
        """
        try:
            with open(filepath, 'r', encoding='utf-8', errors='ignore') as f:
                return sum(1 for _ in f)
        except Exception:
            return 0

    def _generate_tree(self, root: str) -> str:
        """生成目录树

        Args:
            root: 根目录

        Returns:
            目录树文本
        """
        lines = []
        root_name = os.path.basename(root) or root
        lines.append(f"{root_name}/")

        self._walk_tree(root, "", 0, lines)

        return '\n'.join(lines)

    def _walk_tree(self, path: str, prefix: str, depth: int, lines: list[str]) -> None:
        """递归生成目录树

        Args:
            path: 当前路径
            prefix: 前缀
            depth: 当前深度
            lines: 输出行列表
        """
        if depth >= self._max_depth:
            return

        try:
            entries = sorted(os.listdir(path))
        except PermissionError:
            return

        # 分离目录和文件
        dirs = []
        files = []
        for entry in entries:
            full_path = os.path.join(path, entry)
            if os.path.isdir(full_path):
                if entry not in IGNORE_DIRS and not entry.startswith('.'):
                    dirs.append(entry)
            else:
                files.append(entry)

        # 限制显示的文件数
        if len(files) > 20:
            files = files[:20]
            files.append(f"... ({len(files)} 个文件)")

        # 输出目录
        for i, d in enumerate(dirs):
            is_last_dir = (i == len(dirs) - 1) and len(files) == 0
            connector = "└── " if is_last_dir else "├── "
            lines.append(f"{prefix}{connector}{d}/")

            new_prefix = prefix + ("    " if is_last_dir else "│   ")
            self._walk_tree(os.path.join(path, d), new_prefix, depth + 1, lines)

        # 输出文件
        for i, f in enumerate(files):
            is_last = i == len(files) - 1
            connector = "└── " if is_last else "├── "
            lines.append(f"{prefix}{connector}{f}")

    def _read_readme(self, root: str) -> str:
        """读取 README 文件

        Args:
            root: 根目录

        Returns:
            README 内容
        """
        readme_names = ['README.md', 'README.rst', 'README.txt', 'README', 'readme.md']

        for name in readme_names:
            filepath = os.path.join(root, name)
            if os.path.exists(filepath):
                try:
                    with open(filepath, 'r', encoding='utf-8', errors='ignore') as f:
                        content = f.read()
                        # 限制长度
                        if len(content) > 5000:
                            content = content[:5000] + "\n\n... (内容已截断)"
                        return content
                except Exception:
                    pass

        return ""

    @staticmethod
    def _generate_hash(path: str) -> str:
        """生成路径哈希"""
        import hashlib
        return hashlib.sha256(path.encode()).hexdigest()[:16]
