"""SSH 连接池管理器"""

import threading
from typing import Optional

import paramiko

from ..models.schemas import SSHConfig, SSHSession, SystemType, now_iso, generate_session_id
from .adaptive import detect_remote_os


class SSHConnectionManager:
    """线程安全的 SSH 连接池"""

    def __init__(self):
        """初始化连接管理器"""
        self._lock = threading.Lock()
        # session_id -> (client, session, jump_client)  jump_client 可能为 None
        self._sessions: dict[str, tuple[paramiko.SSHClient, SSHSession, Optional[paramiko.SSHClient]]] = {}

    def _build_proxy_sock(self, config: SSHConfig):
        """根据配置构建到目标主机的预连接 socket（代理或跳板机）

        Args:
            config: SSH 连接配置

        Returns:
            (sock, jump_client) 元组；无代理时返回 (None, None)
        """
        # 跳板机优先（ProxyJump）
        if config.jump_host:
            jump_client = paramiko.SSHClient()
            jump_client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            jump_kwargs = {
                "hostname": config.jump_host,
                "port": config.jump_port,
                "username": config.jump_username or config.username,
                "timeout": 15,
                "banner_timeout": 30,
            }
            if config.jump_private_key_path:
                jump_kwargs["key_filename"] = config.jump_private_key_path
            elif config.jump_password:
                jump_kwargs["password"] = config.jump_password
            jump_client.connect(**jump_kwargs)
            jump_transport = jump_client.get_transport()
            sock = jump_transport.open_channel(
                "direct-tcpip",
                (config.host, config.port),
                ("", 0),
            )
            return sock, jump_client

        # HTTP / SOCKS5 代理
        if config.proxy_type in ("http", "socks5"):
            from python_socks.sync import Proxy
            from python_socks import ProxyType
            ptype = ProxyType.SOCKS5 if config.proxy_type == "socks5" else ProxyType.HTTP
            proxy = Proxy(
                proxy_type=ptype,
                host=config.proxy_host,
                port=int(config.proxy_port),
                username=config.proxy_username or None,
                password=config.proxy_password or None,
            )
            sock = proxy.connect(dest_host=config.host, dest_port=config.port, timeout=15)
            return sock, None

        return None, None

    def connect(self, config: SSHConfig) -> SSHSession:
        """建立 SSH 连接

        Args:
            config: SSH 连接配置

        Returns:
            SSH 会话对象

        Raises:
            Exception: 连接失败
        """
        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())

        # 构建代理/跳板机 socket（仅当配置了代理或跳板机）
        jump_client = None
        try:
            sock, jump_client = self._build_proxy_sock(config)
        except Exception:
            # 代理建立失败时清理可能已建立的跳板机连接
            if jump_client:
                try:
                    jump_client.close()
                except Exception:
                    pass
            raise

        # 构建连接参数
        connect_kwargs = {
            "hostname": config.host,
            "port": config.port,
            "username": config.username,
            "timeout": 15,
            "banner_timeout": 30,
        }
        if sock is not None:
            connect_kwargs["sock"] = sock

        # 认证方式
        if config.private_key_path:
            connect_kwargs["key_filename"] = config.private_key_path
            if config.private_key_passphrase:
                connect_kwargs["passphrase"] = config.private_key_passphrase
        elif config.password:
            connect_kwargs["password"] = config.password

        # 建立连接
        try:
            client.connect(**connect_kwargs)
        except Exception:
            if jump_client:
                try:
                    jump_client.close()
                except Exception:
                    pass
            raise

        # 设置保活
        transport = client.get_transport()
        if transport:
            transport.set_keepalive(30)

        # 检测远程系统类型
        system_type = self._detect_os(client)

        # 创建会话
        session_id = generate_session_id()
        session = SSHSession(
            session_id=session_id,
            config=config,
            system_type=system_type,
            connected=True,
            connected_at=now_iso(),
        )

        with self._lock:
            self._sessions[session_id] = (client, session, jump_client)

        return session

    def execute(self, session_id: str, command: str, timeout: int = 60) -> tuple[int, str, str]:
        """执行远程命令

        Args:
            session_id: 会话 ID
            command: 命令字符串
            timeout: 超时时间（秒）

        Returns:
            (exit_code, stdout, stderr) 元组

        Raises:
            KeyError: 会话不存在
        """
        client = self._get_client(session_id)

        # 更新活动时间
        with self._lock:
            if session_id in self._sessions:
                _, session, _ = self._sessions[session_id]
                session.last_activity = now_iso()

        # 执行命令
        stdin, stdout, stderr = client.exec_command(command, timeout=timeout)
        exit_code = stdout.channel.recv_exit_status()

        stdout_str = stdout.read().decode("utf-8", errors="replace")
        stderr_str = stderr.read().decode("utf-8", errors="replace")

        return exit_code, stdout_str, stderr_str

    def disconnect(self, session_id: str) -> bool:
        """断开 SSH 连接

        Args:
            session_id: 会话 ID

        Returns:
            是否成功断开
        """
        with self._lock:
            client, session, jump_client = self._sessions.pop(session_id, (None, None, None))
            if client:
                try:
                    client.close()
                except Exception:
                    pass
                if jump_client:
                    try:
                        jump_client.close()
                    except Exception:
                        pass
                return True
            return False

    def get_session(self, session_id: str) -> Optional[SSHSession]:
        """获取会话信息

        Args:
            session_id: 会话 ID

        Returns:
            会话对象，不存在返回 None
        """
        with self._lock:
            _, session, _ = self._sessions.get(session_id, (None, None, None))
            return session

    def list_sessions(self) -> list[SSHSession]:
        """列出所有活跃会话

        Returns:
            会话列表
        """
        with self._lock:
            return [session for _, session, _ in self._sessions.values()]

    def is_connected(self, session_id: str) -> bool:
        """检查会话是否连接

        Args:
            session_id: 会话 ID

        Returns:
            是否连接
        """
        with self._lock:
            if session_id not in self._sessions:
                return False
            client, _, _ = self._sessions[session_id]
            transport = client.get_transport()
            return transport is not None and transport.is_active()

    def disconnect_all(self) -> None:
        """断开所有连接"""
        with self._lock:
            for client, _, jump_client in self._sessions.values():
                try:
                    client.close()
                except Exception:
                    pass
                if jump_client:
                    try:
                        jump_client.close()
                    except Exception:
                        pass
            self._sessions.clear()

    def _get_client(self, session_id: str) -> paramiko.SSHClient:
        """获取 SSH 客户端

        Args:
            session_id: 会话 ID

        Returns:
            SSH 客户端

        Raises:
            KeyError: 会话不存在
        """
        with self._lock:
            if session_id not in self._sessions:
                raise KeyError(f"会话 {session_id} 不存在")
            client, _, _ = self._sessions[session_id]
            return client

    def _detect_os(self, client: paramiko.SSHClient) -> SystemType:
        """检测远程操作系统类型

        Args:
            client: SSH 客户端

        Returns:
            系统类型
        """
        try:
            return detect_remote_os(client)
        except Exception:
            return SystemType.UNKNOWN

    def __del__(self):
        """析构时断开所有连接"""
        try:
            self.disconnect_all()
        except Exception:
            pass
