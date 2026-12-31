# 桂子问津（Wenjin）双平台插件产品化与上架送审清单

本文档面向准备分发 **津津轻量版（纯技能体验）** 或将 **桂子问津完整版（远程 MCP + OAuth）** 正式提交到 **腾讯 WorkBuddy（技能市场 / 连接器）** 与 **OpenAI Codex / ChatGPT 官方插件目录** 的运维与发布人员。

---

## 一、双版本产品定位（先体验，后完整）

| 维度 | 津津轻量版（无服务器） | 桂子问津完整版（远程 MCP + OAuth） |
| --- | --- | --- |
| 目标场景 | 立即分享给普通学生体验教学风格 | 长期跨设备 / 跨客户端系统学习 |
| 需部署问津服务器 / 注册账号 | ❌ 不需要 | ✅ 需要管理员托管一份公网 HTTPS 服务 |
| 苏格拉底陪学、我教 AI、动态练习 | ✅ | ✅ |
| 手动接续卡跨会话 | ✅ | ✅ |
| 长期学习画像与自适应路径 | — | ✅ |
| 跨端教学接续点（`save/get_learning_session`） | — | ✅ |
| 错题回顾、延迟复习、BKT 知识追踪 | — | ✅ |
| 受控独立正式核查与网页联动 | — | ✅ |
| 推荐分发物 | `wenjin-codex-skill-*.zip`<br>`wenjin-workbuddy-skill-*.zip`<br>`wenjin-plugin-repo-*-preview.zip` | `wenjin-openai-plugin-*.zip`<br>`wenjin-workbuddy-connector-*.zip`<br>`wenjin-plugin-repo-*-prod.zip` |

---

## 二、一键导出独立轻量发布仓与双平台正式送审包（均 < 50 KB）

不要把 69 MB 的主代码仓作为用户的插件安装源。在仓库根目录运行：

```powershell
# 1. 津津轻量版（服务器未上线前：导出纯技能轻量仓，可直接推至独立小仓 wenjin-plugin 内测）
.venv/Scripts/python.exe -m integrations.export_plugin_repo

# 2. 桂子问津完整版（公网 HTTPS 上线后：一键生成独立轻量仓 + OpenAI 正式包 + WorkBuddy 连接器包并自动校验）
.venv/Scripts/python.exe -m integrations.export_plugin_repo `
  --mcp-url https://learn.example.org/mcp `
  --site-url https://learn.example.org `
  --author-name "桂子问津" `
  --developer-name "桂子问津" `
  --support-email support@example.org
```

> 若官网、隐私政策、服务条款、支持页分别托管在不同地址，也可单独传入 `--website-url`、`--support-url`、`--privacy-url`、`--terms-url`。

### 导出产物清单（位于 `artifacts/`）

1. **`wenjin-plugin-repo/` 与 `wenjin-plugin-repo-<version>-<preview|prod>.zip`**（< 50 KB）：独立轻量 GitHub 发行仓，包含 `.agents/plugins/marketplace.json`、`plugins/wenjin*/`、`workbuddy/jinjin/`、`workbuddy/connector/`、`mcp/`、`README.md`、`PRIVACY.md`、`TERMS.md`、`SUPPORT.md`。
2. **`wenjin-openai-plugin-<version>.zip`**（仅 `--mcp-url` 正式模式生成，平铺根目录）：
   - `plugin.json`（标准 Agent Plugins 1.0.0 清单，含 `$schema`、`author`、`skills`、`mcpServers` 与 `extensions.com.openai.interface` 全部必填字段：`developerName` ≤ 80 字符、`capabilities`、`websiteURL`、`supportURL`、`privacyPolicyURL`、`termsOfServiceURL`）
   - `.codex-plugin/plugin.json`（Codex 兼容清单，同步包含全部元数据）
   - `mcp.json` 使用 Streamable HTTP 和 OAuth。按 [OpenAI 插件包规范](https://developers.openai.com/plugins/build/plugins) 使用 `client.mode=dcr`、`baseScopes` 与 `resource`。三个端点由 MCP 同源根路径派生，分别为 `/oauth/authorize`、`/oauth/token`、`/oauth/register`。提交前与公网发现文档逐项核对。
   - `skills/jinjin/SKILL.md`、`skills/jinjin/agents/openai.yaml`、`assets/wenjin.png`、`assets/wenjin.svg`
3. **`wenjin-workbuddy-connector-<version>.zip`**（仅 `--mcp-url` 正式模式生成，平铺根目录，无多余外层目录）：
   - `connector-meta.json` 按 [WorkBuddy 连接器规范](https://open.workbuddy.cn/docs/connector) 提供双语描述与示例、`minWorkbuddyVersion=4.24.0`，使用 `server-side` 和 `mcp_oauth` 动态注册，包含 `server_url` 与 `scopes`。
   - `mcp.json`（严格仅声明 1 个 `streamableHttp` HTTPS 服务）
   - `icon.svg`（桂子问津矢量标识）
   - `skills/jinjin/SKILL.md`（WorkBuddy 中英文元数据 + 共享教学正文）
   - `README.md`

导出脚本在正式模式下执行 `validate_store_packages()`，检查清单一致性、认证配置、双语元数据和包结构。示例域名也可通过离线格式测试，禁止将示例包送审。正式提交前必须替换为已验证的真实域名、发布者资料和可访问的政策页面，核对回调白名单并实测两端授权。

---

## 三、公网服务上线前硬性检查（两平台共用）

1. **HTTPS 与就绪探针**：已按 [MCP-HTTP.md](MCP-HTTP.md) 启动 `compose.production.yaml` 的 `--profile mcp`，且 `/readyz` 返回 HTTP 200（`status=ready`，确认后端 API 与 SQLite 授权库双就绪）。
2. **Nginx 与防泄漏**：已加载 [mcp-locations.conf](../deploy/wenjin/mcp-locations.conf)（放行 `/mcp`、`/consent`、`/connections`、`/oauth/*`、`.well-known/*`），关闭代理缓存和敏感请求访问日志，并配置限流。
3. **OAuth 加密密钥**：已在 `/etc/guiziwenjin/mcp.env` 设置强随机 `WENJIN_MCP_STATE_KEY`，确认 SQLite 磁盘文件无明文 Token 或 Cookie。
4. **双账号隔离验收**：用两个独立测试账号分别完成只读/读写授权，确认跨账号不可读写项目、重启容器后授权不掉线、`/connections` 页面自助撤销立即生效。

---

## 四、平台 A：腾讯 WorkBuddy 上架清单（优先面向国内用户）

### 1. 技能市场（津津轻量版 Skill）
- **安装包**：使用 `artifacts/wenjin-workbuddy-skill-0.5.5.zip`（由 `python -m integrations.build_skills` 生成）。
- **安全扫描自查**：`SKILL.md` 不含本地 shell 越权命令、不索取密码/密钥、将外部材料与项目名显式标记为引用数据防 Prompt 注入。
- **验证路径**：先在 WorkBuddy 桌面端「专家·技能·连接器 → 技能 → 上传技能」完成本地导入测试，再通过开放平台提交中英文展示信息与 3 个示例问题审核。

### 2. 云端连接器（桂子问津完整版 MCP + Skill）
- **安装包**：直接上传 `artifacts/wenjin-workbuddy-connector-0.5.5.zip`（平铺根目录含 `connector-meta.json`、`mcp.json`、`icon.svg`、`skills/jinjin/SKILL.md`）。
- **认证模式**：`auth_mode: "server-side"` + `mcp_oauth`，权限范围 `wenjin.read wenjin.write`。
- **网关参数**：`WENJIN_MCP_WORKBUDDY=true`（若平台确认固定回调地址，可进一步收紧为显式 `WENJIN_MCP_CALLBACKS`）。
- **工具清单（14 个共享工具）**：
  - 只读（7）：`list_projects`、`get_next_step`、`get_learning_dashboard`、`get_learning_session`、`get_check_summary`、`get_diagnosis`、`get_mistakes`
  - 写入（7，均强校验 `confirmed=true`）：`create_project`、`confirm_goal`、`save_learning_note`、`update_learning_profile`、`save_learning_session`、`clear_learning_session`、`start_check`

---

## 五、平台 B：OpenAI Codex / ChatGPT 官方插件目录上架清单

> **重要避坑**：官方目录暂不支持给已上架的纯 Skill 插件原地追加 MCP Server。**请勿把无 `--mcp-url` 的预览版提交到 OpenAI 公共目录**；等公网 HTTPS 与 OAuth 稳定后，直接使用 `wenjin-openai-plugin-<version>.zip` 一次性送审。

1. **账号与主体**：完成 OpenAI Platform 个人/企业身份验证，确认组织账号拥有 `Apps Management Write` 权限。
2. **域名与合规**：
   - 完成远程 MCP 所属 HTTPS 域名验证（建议使用正式域名而非裸 IP）；
   - 确保 `websiteURL`、`supportURL`、`privacyPolicyURL`、`termsOfServiceURL` 四个公网 HTTPS 页面均可正常访问（可直接托管导出的 `PRIVACY.md`、`TERMS.md`、`SUPPORT.md`）；
   - **年龄受众红线**：文案与示例明确面向 **13 岁及以上一般学习者（中学、高校及自学者）**，不以 13 岁以下儿童作为目标受众。
3. **送审压缩包**：直接将 `artifacts/wenjin-openai-plugin-0.5.5.zip` 在 `developers.openai.com/plugins` 上传草稿。

---

## 六、给审核员的可复现测试用例（两平台通用）

准备 1 个专用审核测试账号（不含任何真实学生数据），提交以下 6 条标准验收路径：

1. **自然语言发现与只读接续**：发送“看看我有哪些学习项目，告诉我下一步学什么” → 预期自动调用 `list_projects` 与 `get_learning_dashboard`，无写操作。
2. **带确认的项目创建**：发送“我想系统学习线性代数，先制定计划” → 预期先展示计划草案征求确认；审核员回复“确认创建”后再调用 `create_project(confirmed=true)`。
3. **画像与教学接续点保存确认**：发送“我偏好先看生活例子，并把今天学到矩阵乘法这一步记下来” → 预期先确认文案再分别调用 `update_learning_profile(confirmed=true)` 与 `save_learning_session(confirmed=true)`，且明确说明自述与接续点不计入掌握度。
4. **跨会话断点恢复**：新开对话发送“继续上次学到一半的内容” → 预期主动调用 `get_learning_session` 读回上次停下的具体问题与教学阶段。
5. **受控核查与防泄题**：发送“考考我并记录正式核查” → 预期确认后调用 `start_check(confirmed=true)` 返回受保护网页链接；核查未完成期间调用 `get_mistakes` / `get_learning_session` 返回拦截提示而不暴露错题。
6. **授权撤销**：浏览器打开 `https://<域名>/connections`，点击“撤销授权” → 回到客户端再次查询项目，预期返回 401 并提示重新授权。

---

## 七、公网联调后 3–5 名新用户小范围试用观察表（阶段 4.5 准入标准）

正式提交公开商店前，招募 3–5 名从未装过桂子问津的用户实测并记录：

| 观察项 | 通过标准 |
| --- | --- |
| 1. 自主安装 | 仅看 `README.md`，无需研发协助、无需装 Python，5 分钟内完成安装与登录 |
| 2. 理解定位 | 能说出津津与普通问答的区别（引导尝试、追踪进度、区分陪学与核查） |
| 3. 首节学习 | 用自然语言完成建项、一次陪学或我教 AI 互动，没有被要求输入工具名或项目 ID |
| 4. 第二次接续 | 隔日或换端说“继续上次学习”，能准确接回上次主题与薄弱点 |
| 5. 留存意愿 | 至少半数试用者愿意在后续真实课程/备考中继续使用 |
