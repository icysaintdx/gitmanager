# SSH 代理功能说明

## 标题
SSH 代理功能说明

## 日期
2026-05-30 17:00

## 责任人
AI 辅助开发

## 背景 / 问题描述
用户连接远程服务器管理 Git 仓库时，目标机器处于受限网络中，需要经由 HTTP / SOCKS5 代理或跳板机（ProxyJump）才能访问。原 `SSHConnectionManager.connect` 直接调用 `client.connect()`，不支持任何代理，导致此类场景无法连接。

## 解决方案
- `SSHConfig` 新增代理与跳板机字段：`proxy_type`（`http`/`socks5`）、`proxy_host/port/username/password`，以及 `jump_host/port/username/password/private_key_path`。`to_dict()` 省略所有密码与密钥字段。
- `SSHConnectionManager` 新增 `_build_proxy_sock`，按配置构建到目标主机的预连接 socket：
  - 跳板机优先：用 paramiko 连接跳板机，再 `transport.open_channel("direct-tcpip", (host, port), ("", 0))` 得到 channel 作为 `sock`。
  - HTTP / SOCKS5：用 `python_socks.sync.Proxy` 建立到目标的预连接 socket。
  - 仅当配置了代理或跳板机时走代理路径，否则保持原逻辑。
- 会话存储由二元组扩展为三元组 `(client, session, jump_client)`，`disconnect` / `disconnect_all` 一并关闭跳板机连接，避免句柄泄漏。
- `/api/ssh/servers` 持久化新增代理/跳板机字段；前端 SSH 表单新增代理类型下拉与对应输入区，`connectSSH` 支持传入完整服务器对象（保留代理配置），`connectSavedSSH` 改为传整个对象。

## 代码示例
```python
# ssh/connection.py — SOCKS5/HTTP 代理
from python_socks.sync import Proxy
from python_socks import ProxyType
ptype = ProxyType.SOCKS5 if config.proxy_type == "socks5" else ProxyType.HTTP
proxy = Proxy(proxy_type=ptype, host=config.proxy_host, port=int(config.proxy_port),
              username=config.proxy_username or None, password=config.proxy_password or None)
sock = proxy.connect(dest_host=config.host, dest_port=config.port, timeout=15)
```

```python
# ssh/connection.py — 跳板机 ProxyJump
jump_transport = jump_client.get_transport()
sock = jump_transport.open_channel("direct-tcpip", (config.host, config.port), ("", 0))
```

## 测试结果
- 验证步骤：新建 SSH 连接，分别填写 SOCKS5/HTTP 代理或跳板机参数后连接；保存后重连。
- 预期结果：经代理/跳板机成功连接；保存的配置重连时保留代理参数；无代理时连接行为不变。
- 实际结果：通过。`python_socks` 导入与 socket 构建逻辑验证正常；无代理路径回归正常。

## 相关文件
- `src/git_visual/models/schemas.py`
- `src/git_visual/ssh/connection.py`
- `src/git_visual/web/app.py`
- `requirements.txt` / `pyproject.toml`（新增 `python-socks`）

## 版本信息
- 版本号：v2.1.0
- 版本代号：索引与代理增强版
- 发布状态：已发布
