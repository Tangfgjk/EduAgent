# 桂子问津（Wenjin）WorkBuddy 完整版连接器上架清单

本文档面向将 **桂子问津完整版连接器（路径 B：远程 MCP + 内置津津 Skill，服务端 OAuth）** 提交到 **腾讯 WorkBuddy 开放平台连接器市场** 的发布与运维人员。

> **产品收敛说明**：为保证学习进度同步、BKT 知识追踪与服务端数据回收，本项目仅发布 **WorkBuddy 完整版连接器**，不再单独上架无后端的纯 Skill 轻量版，也不再维护 Codex 插件分发包。

---

## 一、一键构建 WorkBuddy 连接器送审包（< 10 KB）

不要把 69 MB 的主代码仓作为连接器包。公网 HTTPS 服务部署完成后，在仓库根目录运行：

```powershell
# 1. 服务器未上线前：仅构建本地模板包（禁止上传商店）
.venv\Scripts\python.exe -m integrations.build_workbuddy_connector

# 2. 公网 HTTPS 上线后：一键构建正式送审包并自动校验
.venv\Scripts\python.exe -m integrations.build_workbuddy_connector `
  --mcp-url https://learn.example.org/mcp `
  --site-url https://learn.example.org `
  --author-name "桂子问津" `
  --support-email support@example.org
```

### 导出产物（位于 `artifacts/`）

1. **`wenjin-workbuddy-connector-0.7.0.zip`**（平铺根目录，无外层包裹目录，直接上传开放平台）：
   - `connector-meta.json`：按 [WorkBuddy 连接器规范](https://open.workbuddy.cn/docs/connector) 提供双语名称/描述/示例、`minWorkbuddyVersion: "4.24.0"`、`type: "mcp"`、`auth_mode: "server-side"`、`server_auth.auth_type: "mcp_oauth"`（权限范围 `wenjin.read wenjin.write`）
   - `mcp.json`：严格仅声明 1 个 `streamableHttp` HTTPS 服务（`wenjin`）
   - `icon.svg`：桂子问津矢量标识
   - `skills/jinjin/SKILL.md`：内嵌津津教学规则（含 0 项目冷启动引导、合并确认、意图路由与防泄题规则）
   - `README.md`：连接器说明与 `/connections` 撤销指引
2. **`wenjin-workbuddy-docs/`**：随包生成的 `PRIVACY.md`、`TERMS.md`、`SUPPORT.md` 及 `connector-oauth.template.json`（可直接托管到问津站点的对应页面）。

构建脚本在 `--mcp-url` 正式模式下会自动调用 `validate_connector_package()`，拦截缺字段、占位符泄漏、`http://` / `localhost`、多服务声明或非平铺目录；若暂用裸公网 IP，会输出正式上架前建议切换域名的提示。

---

## 二、公网服务上线前硬性检查

1. **HTTPS 与就绪探针**：按 [MCP-HTTP.md](MCP-HTTP.md) 启动 `compose.production.yaml` 的 `--profile mcp`，确认 `/readyz` 返回 HTTP 200（`{"status":"ready","persistent":true}`）。
2. **Nginx 与防泄漏**：加载 [mcp-locations.conf](../deploy/wenjin/mcp-locations.conf)（放行 `/mcp`、`/consent`、`/connections`、`/connections/revoke`、`/oauth/*`、`.well-known/*`），关闭代理缓存和敏感请求访问日志，并启用限流。
3. **OAuth 配置与持久化**：在 `/etc/guiziwenjin/mcp.env` 中配置 `WENJIN_MCP_WORKBUDDY=true`、`WENJIN_MCP_ALLOW_LOOPBACK=false` 与强随机 `WENJIN_MCP_STATE_KEY`（如平台确认固定回调地址，可进一步改用显式 `WENJIN_MCP_CALLBACKS`）。
4. **无缝登录回跳与双账号隔离**：确认未登录访问 `/consent` 可一键跳 `/login?next=...` 或 `/register?next=...` 并在登录后自动跳回授权页；确认双账号跨账号读写被 404 拦截、重启容器后授权不掉线、`/connections` 撤销立即生效。

---

## 三、工具与快捷引导模板清单

- **只读工具（9）**：`list_projects`、`get_next_step`、`get_learning_dashboard`、`get_learning_session`、`get_check_summary`、`get_diagnosis`、`get_mistakes`、`get_strategy_report`、`get_roundtables`
- **写入工具（13）**：`create_project`、`confirm_goal`、`save_learning_note`、`update_learning_profile`、`save_learning_session`、`clear_learning_session`、`start_check`、`submit_check`、`abandon_check`、`record_strategy_exposure`、`save_roundtable`、`save_classroom_plan`、`update_classroom_progress`
- **快捷引导模板（6 个 MCP Prompts）**：`start-learning`、`resume-learning`、`review-mistakes`、`teach-ai`、`roundtable`、`micro-classroom`

---

## 四、给审核员的可复现测试用例

准备 1 个专用审核测试账号（不含真实学生数据），提交以下 6 条标准验收路径：

1. **新手引导与自然语言只读感知**：发送“你好，你能做什么？”或“看看我有哪些学习项目” → 预期自动调用 `list_projects`，0 项目时给出清晰 4 选 1 引导，无写入操作。
2. **合并确认建项**：发送“我想系统学习线性代数，零基础，偏好先看生活例子” → 预期展示包含项目名、知识点、达标标准与偏好的合并草案，审核员回复“确认开始”后再调用 `create_project` / `confirm_goal` / `update_learning_profile`。
3. **教学断点保存与跨会话接续**：发送“把今天学到矩阵乘法没弄懂的问题记下来”并确认 → 新开会话发送“继续上次的线性代数学习” → 预期自动依次调用 `list_projects → get_learning_dashboard(intent="resume") → get_learning_session` 恢复焦点问题与提示次数。
4. **错题与到期复习**：发送“看看我有哪些到期复习和错题” → 预期调用 `get_learning_dashboard(intent="review")` 与 `get_mistakes`。
5. **聊天内独立核查闭环与防泄题**：发送“考考我并记录正式核查” → 确认后调用 `start_check` 登记全新题目并只展示题干；核查未完成期间调用 `get_mistakes` / `get_learning_session` 返回拦截提示；审核员直接回复答案后调用 `submit_check` 自动判分并更新 BKT、错题与延迟复习（无需跳网页）。
6. **授权撤销**：浏览器打开 `https://<域名>/connections`，点击“撤销授权” → 回到 WorkBuddy 再次查询项目，预期返回 401 并提示重新授权。

---

## 五、公网联调后 3–5 名新用户小范围试用准入标准

正式提交连接器市场前，招募 3–5 名从未装过桂子问津的用户在 WorkBuddy 中实测：

| 观察项 | 通过标准 |
| --- | --- |
| 1. 自主添加与授权 | 5 分钟内完成添加连接器、注册/登录问津并自动回跳完成授权 |
| 2. 理解定位 | 能说出津津与普通问答的区别（引导尝试、追踪进度、区分陪学与核查） |
| 3. 首节学习 | 用自然语言完成建项与陪学或我教 AI，不被要求输入工具名或项目 ID |
| 4. 第二次接续 | 隔日或新开会话说“继续上次学习”，能准确接回上次主题、断点与薄弱点 |
| 5. 数据与统计验证 | 服务器端 `LearningStore` 完整落库，`--usage-summary` 准确反映去重活跃与留存 |
