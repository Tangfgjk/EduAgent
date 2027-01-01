# 桂子问津 WorkBuddy 远程 MCP 与 OAuth 部署指南

管理员部署一次公网 HTTPS 服务。学习者在 **WorkBuddy** 中添加「桂子问津」连接器，按引导登录问津账号并确认授权即可使用，无需下载问津源码、复制登录令牌或安装 Python。

| 连接方式 | 保存位置 | 适用场景 |
| --- | --- | --- |
| Streamable HTTP + OAuth（正式推荐） | 授权时选中的问津 Web 账号 | **WorkBuddy 完整版连接器**，服务端完整保存学习记录、BKT 诊断与匿名统计 |
| [本地 stdio](MCP.md) | 本机 SQLite 开发库 | 无公网服务器时的本机开发与功能调试 |

两套空间不自动同步（如需将本机开发库项目显式迁移到云端账号，参见 [MCP.md](MCP.md#个人学习记录导出与本地迁移至云端)）。只想查看项目时选择“仅允许读取”；需要建项、改目标、记画像/反思、保存/清理教学断点或启动正式核查时，客户端需申请读写权限，学习者在授权页选择“允许读取和写入”。[14 个共享工具的输入要求](MCP.md#工具与边界)与本地调试模式一致。

---

## 一、本机联调启动

先在包含本分支改动的问津上启用账号认证，确认能登录。示例中 Web 在 3782，后端在 8001（MCP Python SDK >= 1.30.0 且 < 2.0）：

```powershell
.venv/Scripts/python.exe -m wenjin.mcp_http --issuer http://127.0.0.1:8791 --web http://127.0.0.1:3782 --api http://127.0.0.1:8001 --workbuddy --port 8791
```

- 网关和登录页需要同一主机和协议以读取问津的 HttpOnly 登录 Cookie（开发联调请统一用 `127.0.0.1`，勿混用 `localhost`）。
- 访问 `http://127.0.0.1:8791/.well-known/oauth-protected-resource/mcp` 可检查服务发现信息；未授权请求 `/mcp` 返回 401 与 `WWW-Authenticate` 头。
- 未登录访问 `/consent` 或 `/connections` 时，页面会直接提供同标签页登录/注册入口（`?next=...`），登录或注册完成后自动整页跳回授权确认页。授权票据 5 分钟后失效。

---

## 二、WorkBuddy 云端连接器配置

按 [腾讯 WorkBuddy 连接器规范](https://open.workbuddy.cn/docs/connector)，云端动态注册需要公网可访问的 HTTPS 服务。使用 `python -m integrations.build_workbuddy_connector --mcp-url https://<域名>/mcp` 可直接生成完整连接器包，其中 `connector-meta.json` 的服务端授权片段为：

```json
{
  "auth_type": "mcp_oauth",
  "data": {
    "mcp_oauth": {
      "server_url": "https://learn.example.org/mcp",
      "scopes": "wenjin.read wenjin.write"
    }
  }
}
```

网关启用 `--workbuddy`（或环境变量 `WENJIN_MCP_WORKBUDDY=true`）时按平台规范放行 WorkBuddy 云端回调域名；若平台确认固定回调地址，可关闭 `--workbuddy` 并改为显式 `--callback https://实际域名/实际回调路径`。

---

## 三、生产环境 Docker 部署

1. 从仓库根目录构建当前源码镜像：`docker build -f deploy/wenjin/Dockerfile -t guiziwenjin:v26-mcp .`（应用与网关共用容器网络命名空间，API 仅监听容器内 `127.0.0.1:8001`，主机回环映射 `3782` 和 `8791`）。
2. 为 UID/GID 10001 预建专用持久化目录 `/opt/guiziwenjin/data/system/mcp-oauth`（权限 `0700`），复制 [mcp.env.example](../deploy/wenjin/mcp.env.example) 到 `/etc/guiziwenjin/mcp.env`，填入真实 HTTPS 域名与随机 32+ 字节 `WENJIN_MCP_STATE_KEY`（保持 `WENJIN_MCP_WORKBUDDY=true`、`WENJIN_MCP_ALLOW_LOOPBACK=false`）。
3. 启动服务：
   ```bash
   docker compose -f deploy/wenjin/compose.production.yaml --profile mcp up -d
   ```
   内部探针 `/healthz` 检查进程存活，`/readyz` 检查授权 SQLite 可写且后端 `/health/ready` 就绪（均仅内部访问，不经 Nginx 暴露）。
4. 在 Nginx 的 `http` 块定义 `limit_req_zone $binary_remote_addr zone=wenjin_oauth:10m rate=5r/s;`，在对应 HTTPS `server` 块引入 [mcp-locations.conf](../deploy/wenjin/mcp-locations.conf)（已覆盖 `/mcp`、`/consent`、`/connections`、`/connections/revoke`、`/oauth/*`、`.well-known/*`），关闭代理缓存和敏感请求访问日志。

---

## 四、授权安全、持久化与匿名使用统计

- **加密持久化**：启用 `--state-db` / `WENJIN_MCP_STATE_DB` 后，客户端注册与 OAuth 授权落盘 SQLite；访问/刷新令牌仅存 SHA-256 摘要，上游会话经 `WENJIN_MCP_STATE_KEY` Encrypt-then-MAC 加密存储，重启容器不断连。访问令牌最长 15 分钟，整次授权最长 8 小时，用户可随时访问 `/connections` 一键撤销。
- **匿名使用统计（仅服务端运维可见，不对外暴露 HTTP）**：同一 SQLite 记录不含任何对话、题干、参数或明文账号 ID 的接口统计（单向密钥哈希用户桶、客户端名、工具/模板名、成功/错误/拒写与耗时，保留 90 天）。管理员可随时在服务器查看：
  ```bash
  python -m wenjin.mcp_http --usage-summary --state-db /opt/guiziwenjin/data/system/mcp-oauth/grants.sqlite3 --days 30
  ```

---

## 五、自动化复测

```powershell
.venv/Scripts/python.exe -m pytest -q tests/multi_user/test_mcp_http.py tests/multi_user/test_companion_mcp.py integrations/test_workbuddy_connector.py
```
