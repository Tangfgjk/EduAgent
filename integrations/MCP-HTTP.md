# 问津远程 MCP 试用指南

管理员部署一次服务。学习者只需安装[津津 Skill](README.md)，在客户端连接管理员提供的 `https://域名/mcp`，用浏览器登录问津并选择权限。不需要下载问津源码、复制登录令牌或安装 Python。当前仓库提供网关代码和本机验收方法，尚无随包提供的公共服务地址。

| 连接方式 | 保存位置 | 能力 |
| --- | --- | --- |
| [本地 stdio](MCP.md) | 当前系统账号的专用库 | 无需部署，适合个人试用 |
| Streamable HTTP + OAuth | 授权时选中的问津 Web 账号 | 两端可接续项目，正式核查在问津网页完成 |

两套空间不自动同步（如需将本机项目显式迁移到云端账号，参见 [MCP.md](MCP.md#个人学习记录导出与本地迁移至云端)）。只想查看项目时选择“仅允许读取”。需要创建项目、确认目标、记录反思、更新画像、保存/清理跨端教学接续或启动核查时，客户端需要申请两项权限，学习者还要在授权页选择“允许读取和写入”。[14 个共享工具的输入要求](MCP.md#工具与边界)沿用本地版本（含 `get_learning_dashboard`、`get_learning_session`、`save_learning_session`、`clear_learning_session`、`get_mistakes`、`update_learning_profile`）。只有 7 个只读工具时，直接构造写调用也会被拒绝。

## 本机启动

先在包含本分支改动的问津上启用账号认证，确认能登录。示例中 Web 在 3782，后端在 8001。使用已安装项目服务端依赖的虚拟环境，MCP Python SDK 至少为 1.30.0 且低于 2.0。仓库根目录运行以下命令。

```powershell
.venv/Scripts/python.exe -m wenjin.mcp_http --issuer http://127.0.0.1:8791 --web http://127.0.0.1:3782 --api http://127.0.0.1:8001 --port 8791
```

- 用同一浏览器打开 `http://127.0.0.1:3782/login` 登录，避免混用 localhost 与 127.0.0.1。网关和登录页需要同一主机和协议以读取问津的 HttpOnly 登录 Cookie。若站点要求 Secure Cookie，使用 HTTPS 测试站。仅在可信开发机用临时学生账号进行 HTTP 回环试验，浏览器 Cookie 不区分端口。
- 访问 `http://127.0.0.1:8791/.well-known/oauth-protected-resource/mcp` 可检查发现信息。未授权请求 `/mcp` 应返回 401 和包含资源元数据地址的 WWW-Authenticate 响应头。
- 界面显示登录提示时，在同一浏览器完成登录并刷新授权页。核对账号、回调域名和发起操作的客户端。客户端名称为自报信息。授权页 5 分钟后失效，超时请重新发起连接。

## Codex

全新配置使用服务名 `wenjin`，与津津的工具指引一致。已安装同名本地服务时，使用单独的测试配置，避免覆盖它。正式部署后将 URL 替换为管理员提供的 HTTPS 地址。

```powershell
codex mcp add wenjin --url http://127.0.0.1:8791/mcp
codex mcp login wenjin --oauth-client-registration dcr --scopes wenjin.read,wenjin.write
codex mcp get wenjin
```

如果添加时已自动完成授权，可以跳过登录命令。打开新会话，请津津“用 wenjin 列出项目，先告诉我当前空间”。应返回 `space=web`。首次使用可请求拟定一个代数项目，确认后再创建，随后核对问津网页项目列表。使用另一客户端登录同一问津账号可继续读取。不要将浏览器授权链接、Cookie 或密钥发给模型。

## WorkBuddy

[腾讯连接器接入说明](https://open.workbuddy.cn/docs/connector)中云端动态注册需要外部可访问的 HTTPS 服务。应在连接器的服务端授权配置中使用 `auth_mode` 为 `server-side`，将以下片段作为 `server_auth`，把示例域名改成实际的 MCP 地址。以下仅为授权配置，完整连接器还要在平台配置元信息、工具和发布流程。未部署时仍可使用[本地 stdio 连接](MCP.md#本地配置)。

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

云端流程不需要把学生的问津令牌写进 JSON。网关启用 `--workbuddy` 时按平台说明允许指定名称及回调域名，包含多级子域名和平台列出的预发布主机。若希望只放行已核实的固定回调，可省略该选项，使用一个或多个 `--callback https://实际域名/实际回调路径`。上线前需与平台确认回调地址是否固定。每次授权仍要求与客户端注册的 URI 匹配。

## 管理员部署

**4.3.0 容器说明**　从仓库根目录使用 `docker build -f deploy/wenjin/Dockerfile -t guiziwenjin:v26-mcp .` 构建当前源码，或通过 `WENJIN_IMAGE` 指向经过验证的相同版本镜像。旧标签可能只有旧包名。应用和网关共用网络命名空间，API 固定监听容器内 `127.0.0.1:8001`，仅由应用容器向主机回环映射 3782 和 8791。关闭 mcp profile 时 8791 仍预留。不要单独复制网关段。应用重建时同一 Compose 项目内一起重建网关。

先按原生产流程配置应用、数据库和持久卷。为 UID/GID 10001 预建专用目录 `/opt/guiziwenjin/data/system/mcp-oauth`，限制目录为 0700，替换示例中的域名和密钥，保留稳定密钥。网关在应用健康后启动。`/healthz` 只反映进程存活，`/readyz` 检查授权库可开启事务、上游 `/health/ready` 返回就绪。生产要求 `persistent=true`。两个探针都只在内部访问，不经 Nginx 暴露。启动前可按[4.3.0 验收记录](ACCEPTANCE-430.md)复测。

1. 准备已有有效证书的问津 HTTPS 站点，保留原有登录和学习页面。先部署包含本分支的问津 API，开启身份认证，检查反向代理仅允许可信的登录入口。确认目标站点没有其他服务占用下述路由。
2. 在同一台机器启动网关，示例命令为 `python -m wenjin.mcp_http --issuer https://learn.example.org --api http://127.0.0.1:8001 --state-db /opt/guiziwenjin/data/system/mcp-oauth/grants.sqlite3 --allow-loopback --workbuddy`；或使用 [compose.production.yaml](../deploy/wenjin/compose.production.yaml) 中的可选 `mcp` profile（复制 [mcp.env.example](../deploy/wenjin/mcp.env.example) 到 `/etc/guiziwenjin/mcp.env` 后执行 `docker compose -f deploy/wenjin/compose.production.yaml --profile mcp up -d`）。默认只监听 `127.0.0.1:8791`，并提供内部健康检查 `/healthz` 与登录用户自助撤销页 `/connections`。
3. 参考 [Nginx 片段](../deploy/wenjin/mcp-locations.conf)（已包含 `/connections` 与 `/connections/revoke`）。在 Nginx 的 http 块定义 `limit_req_zone $binary_remote_addr zone=wenjin_oauth:10m rate=5r/s;`，在对应 TLS server 块包含片段。检查 `nginx -t` 后再安排加载。保留原始 Host 和非标准端口，关闭缓存和访问日志，避免网关前的代理、监控和错误日志记录密钥、授权码、Cookie、票据或表单。按试用人数调整限流。
4. 按 [MCP 授权规范](https://modelcontextprotocol.io/specification/latest/basic/authorization)和 [OpenAI 插件授权说明](https://developers.openai.com/plugins/build/auth)核对发现信息、资源地址和 S256。分别从真实客户端验收只读、写入、两账号隔离和撤销，再开放试用。

## 授权与运维限制

- 网关只向固定问津 API 发送该学生的登录凭据。MCP 客户端拿到的是独立的不透明令牌。网关收到工具请求时会重新验证登录状态和账号，后端仍按原有鉴权逻辑检查每次学习操作。项目、自述等内容可能被宿主模型读取。
- 未申请范围时只允许读取。授权码一次性使用、有效 60 秒，访问令牌最长 15 分钟，刷新后旧令牌对失效。整次授权最长 8 小时。关闭浏览器或清除登录 Cookie 不保证撤销已签发的令牌。客户端可用表单 POST 到 `/oauth/revoke`，携带 `client_id`、`token` 和注册时要求的客户端认证信息。撤销任一令牌会使该对令牌都失效。删除客户端配置是否调用撤销端点由宿主决定。
- 启用 `--state-db`（或环境变量 `WENJIN_MCP_STATE_DB`）后，客户端注册与 OAuth 授权会持久化到本地 SQLite（访问令牌与刷新令牌仅保存 SHA-256 摘要，上游会话经 `WENJIN_MCP_STATE_KEY` 或同目录 `0600` 密钥加密存储），服务重启后已授权连接无需重新登录；未指定 `--state-db` 时退回单进程内存模式。学习者可随时访问 `/connections` 查看并撤销单个或全部外部客户端连接。大规模多副本扩展前仍需演进为共享数据库存储与独立审计日志。
- 本次未部署到公网，也未提交商店审核。WorkBuddy 云端回调和 HTTPS 反向代理仍需在目标环境验收。

## 自动化复测

在临时目录和本机端口运行。若希望包含真实 Codex 程序的集成测试，将 `WENJIN_TEST_CODEX` 指向本机的 Codex 原生可执行文件，未设置时跳过该项。测试创建独立的 CODEX_HOME，不读取生产学习库，不发起模型对话。

```powershell
.venv/Scripts/python.exe -m pytest -q tests/multi_user/test_mcp_http.py tests/multi_user/test_companion_mcp.py integrations/test_skills.py
```

验收使用临时学生账号、问津 FastAPI 路由、真实回环 HTTP 服务和 MCP 客户端。Codex 测试通过 app-server 发起 OAuth，测试程序模拟浏览器提交授权表单，随后由 Codex 查询和创建项目，再从问津 API 核对项目 ID。WorkBuddy 测试用模拟注册请求验证域名限制、客户端密钥、授权及工具发现，不向腾讯发送数据。

## 匿名使用统计与运维汇总

开启 `--state-db` 持久化后，网关会在同一 SQLite 中额外记录**不含任何对话原文、题干、参数或明文账号 ID** 的匿名接口事件（单向密钥哈希后的用户桶、客户端名称、工具/模板名、成功或错误状态与耗时，默认保留 90 天）。管理员可在服务器本机查看最近 30 天的活跃与留存汇总（不对外暴露 HTTP 接口）：

```bash
python -m wenjin.mcp_http --usage-summary --state-db /data/mcp-oauth/grants.sqlite3 --days 30
```
