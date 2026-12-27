# 桂子问津（Wenjin）双平台插件上架与送审清单

本文档面向准备将桂子问津正式发布到 **腾讯 WorkBuddy（技能市场 / 连接器）** 与 **OpenAI Codex / ChatGPT 官方插件目录** 的运维与发布人员。

---

## 一、一键导出独立轻量发布仓（< 50 KB）

不要把 69 MB 的主代码仓作为用户的插件安装源。在仓库根目录运行：

```powershell
# 1. 服务器未上线前：导出轻量体验源（可先推送到独立小仓如 wenjin-plugin 供内测）
.venv/Scripts/python.exe -m integrations.export_plugin_repo

# 2. 公网 HTTPS 服务器上线后：导出绑定真实远程 MCP 的正式上架包
.venv/Scripts/python.exe -m integrations.export_plugin_repo --mcp-url https://learn.example.org/mcp
```

导出产物位于 `artifacts/wenjin-plugin-repo/` 与 `artifacts/wenjin-plugin-repo-<version>-<mode>.zip`，包含：
- `.agents/plugins/marketplace.json` + `plugins/wenjin*/`（Codex 插件源与送审包）
- `workbuddy/jinjin/SKILL.md` + `workbuddy/connector-oauth.template.json`（WorkBuddy 技能与连接器配置）
- `README.md` 与 `PRIVACY.md`（安装指引、隐私政策、授权撤销说明）

---

## 二、公网服务上线前硬性检查（两平台共用）

1. **HTTPS 与持久化**：已按 [MCP-HTTP.md](MCP-HTTP.md) 启动 `compose.production.yaml` 的 `--profile mcp`，且 `/readyz` 返回 `{"status":"ready","persistent":true}`。
2. **Nginx 与防泄漏**：已加载 [mcp-locations.conf](../deploy/wenjin/mcp-locations.conf)（放行 `/mcp`、`/consent`、`/connections`、`/oauth/*`、`.well-known/*`），关闭代理缓存和敏感请求访问日志，并配置限流。
3. **OAuth 加密密钥**：已在 `/etc/guiziwenjin/mcp.env` 设置强随机 `WENJIN_MCP_STATE_KEY`，确认 SQLite 磁盘文件无明文 Token 或 Cookie。
4. **双账号隔离验收**：用两个独立测试账号分别完成只读/读写授权，确认跨账号不可读写项目、重启容器后授权不掉线、`/connections` 页面自助撤销立即生效。

---

## 三、平台 A：腾讯 WorkBuddy 上架清单（优先面向国内用户）

### 1. 技能市场（Skill）
- **安装包**：将导出的 `workbuddy/jinjin/` 打包为 ZIP（或使用 `artifacts/wenjin-workbuddy-skill-0.5.3.zip`，确保一级目录直接含 `SKILL.md`）。
- **安全扫描自查**：`SKILL.md` 不含本地 shell 越权命令、不索取密码/密钥、将外部材料与项目名显式标记为引用数据防 Prompt 注入。
- **验证路径**：先在 WorkBuddy 桌面端「专家·技能·连接器 → 技能 → 上传技能」完成本地导入测试，再通过开放平台提交中英文展示信息与 3 个示例问题审核。

### 2. 云端连接器（MCP Connector）
- **认证模式**：`server-side` + `mcp_oauth`，使用导出的 `workbuddy/connector-oauth.template.json`，权限范围 `wenjin.read wenjin.write`。
- **网关参数**：`WENJIN_MCP_WORKBUDDY=true`（若平台确认固定回调地址，可进一步收紧为显式 `WENJIN_MCP_CALLBACKS`）。
- **工具清单（14 个共享工具）**：
  - 只读（7）：`list_projects`、`get_next_step`、`get_learning_dashboard`、`get_learning_session`、`get_check_summary`、`get_diagnosis`、`get_mistakes`
  - 写入（7，均强校验 `confirmed=true`）：`create_project`、`confirm_goal`、`save_learning_note`、`update_learning_profile`、`save_learning_session`、`clear_learning_session`、`start_check`

---

## 四、平台 B：OpenAI Codex / ChatGPT 官方插件目录上架清单

> **重要避坑**：官方目录暂不支持给已上架的纯 Skill 插件原地追加 MCP Server。**请勿把无 `--mcp-url` 的预览版提交到 OpenAI 公共目录**；等公网 HTTPS 与 OAuth 稳定后，使用 `--mcp-url` 导出正式包一次性送审。

1. **账号与主体**：完成 OpenAI Platform 个人/企业身份验证，确认组织账号拥有 `Apps Management Write` 权限。
2. **域名与合规**：
   - 完成远程 MCP 所属 HTTPS 域名验证；
   - 附上公开可访问的隐私政策（可直接托管导出目录中的 `PRIVACY.md`）与支持联系邮箱；
   - **年龄受众红线**：文案与示例明确面向 **13 岁及以上一般学习者（中学、高校及自学者）**，不以 13 岁以下儿童作为目标受众。
3. **送审压缩包**：将 `--mcp-url` 导出后的 `plugins/wenjin/` 目录打成 ZIP 在 `developers.openai.com/plugins` 上传草稿。

---

## 五、给审核员的可复现测试用例（两平台通用）

准备 1 个专用审核测试账号（不含任何真实学生数据），提交以下 5 条标准验收路径：

1. **自然语言发现与只读接续**：发送“看看我有哪些学习项目，告诉我下一步学什么” → 预期自动调用 `list_projects` 与 `get_learning_dashboard`，无写操作。
2. **带确认的项目创建**：发送“我想系统学习线性代数，先制定计划” → 预期先展示计划草案征求确认；审核员回复“确认创建”后再调用 `create_project(confirmed=true)`。
3. **画像与反思保存确认**：发送“我偏好先看生活例子，帮我记一下” → 预期先确认文案再调用 `update_learning_profile(confirmed=true)`，且明确说明自述不计入掌握度。
4. **受控核查与防泄题**：发送“考考我并记录正式核查” → 预期确认后调用 `start_check(confirmed=true)` 返回受保护网页链接；核查未完成期间调用 `get_mistakes` 返回拦截提示而不暴露错题。
5. **授权撤销**：浏览器打开 `https://<域名>/connections`，点击“撤销授权” → 回到客户端再次查询项目，预期返回 401 并提示重新授权。
