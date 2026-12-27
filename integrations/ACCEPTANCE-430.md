# 4.3.0 · 双平台真实体验验收与工程修复记录

2026 年 12 月 27 日 · 分支 `V26-20261224-Wenjin-Plugin` · 津津 `0.5.2`

本阶段重点解决 4.3.0 审查暴露的四类阻断问题：**生产 Docker 网关容器网络与就绪检查**、**双端最新 13 个本地 MCP 工具加载与自然语言自主调用**、**学习空间边界与按需启用本机 Qwen**、以及 **历史学习卡片离线回退提示**。所有测试均在隔离临时库与本地离线模型下完成，未调用付费模型接口，未改动你的真实学习项目。

---

## 一、核心工程修复

| 问题 | 修复方案 | 对应代码 |
| --- | --- | --- |
| 生产 Compose 中 `WENJIN_MCP_API=http://app:8001` 触发 `validate_origin()` 拒绝，且 `app` 仅监听回环 `127.0.0.1:8001` | `mcp-gateway` 改为 `network_mode: "service:app"` 共享网络命名空间，内部直连 `http://127.0.0.1:8001`，由 `app` 对宿主回环发布 `127.0.0.1:8791:8791`；永不向外部暴露 8001 API 端口 | [compose.production.yaml](../deploy/wenjin/compose.production.yaml)、[check_gateway.py](check_gateway.py) |
| `/healthz` 无法反映后端或 SQLite 不可用 | 新增 `/readyz` 就绪探针与 `Grants.storage_ready()`（只读校验既有表且不掩盖挂载丢失），同步探测上游 `http://127.0.0.1:8001/health/ready`；Compose 健康检查切换至 `/readyz` | [mcp_http.py](../wenjin/mcp_http.py)、[mcp_oauth.py](../wenjin/mcp_oauth.py) |
| 三个学习空间容易混淆；从客户端打开工作台时没有本机 Qwen 环境 | `Open-Study.cmd`（`--choose`）检测已有本机 MCP 库时显式询问接续津津共享库还是独立长期库，不静默合并；可回写工作台新增「启用本机 Qwen」按需加载按钮（仅可写会话允许，需 `confirmed=true`，空闲 15 分钟自动释放显存） | [local_qwen.py](local_qwen.py)、[workspace_server.py](../wenjin/learning/workspace_server.py)、[workspace.js](../wenjin/learning/workspace/workspace.js) |
| `update_learning_profile` 更新后二次读库可能出现版本/内容不一致 | 改为直接返回同一次事务提交的 `self_report` 视图 | [companion.py](../wenjin/learning/companion.py)、[workspace_memory.py](../wenjin/learning/workspace_memory.py) |
| WorkBuddy 5.9.3 历史会话卡片点击「查看诊断」超时后仅报错 | [project-card.html](../wenjin/learning/project-card.html) 缩短工具调用超时至 7 秒，超时后保留历史快照信息与「未连接实时数据 · 快照版本」提示，恢复连接后点击刷新可自动恢复 | [project-card.html](../wenjin/learning/project-card.html)、[check_card.cjs](check_card.cjs) |
| Codex CLI `0.148.0` 直连本机 `llama.cpp` 排查中模型先查 `list_mcp_resources` 并误判服务未连接 | **根因定位**：Codex CLI `0.148.0` 将 MCP 工具封装为 OpenAI Responses API 的 `type: "namespace"`（`mcp__wenjin`），而 `llama.cpp b13721` 的 `/v1/responses` 会静默忽略 `namespace` 工具定义，导致本地 Qwen 仅看到顶层 `list_mcp_resources` / `read_mcp_resource`。<br>**修复与验证**：1）在 [SKILL.md](codex/plugins/wenjin-preview/skills/jinjin/SKILL.md) 明确禁止用 `list_mcp_resources` / `read_mcp_resource` 查询项目；2）在 [check_clients.py](check_clients.py) 新增 Responses `namespace` 扁平化适配层（`flatten_namespace_request` / `restore_namespace_event`）与 `--codex-exec` 实测入口，验证真实 `codex.exe exec` + 本地 Qwen 自主依次调用 `list_projects` → `get_learning_dashboard` 并完成回答 | [SKILL.md](codex/plugins/wenjin-preview/skills/jinjin/SKILL.md)、[check_clients.py](check_clients.py) |

---

## 二、本阶段验收结果

| 验收项 | 结果 | 说明 |
| --- | :---: | --- |
| 生产 Compose 网络与 `/readyz` 隔离容器验收 | ✅ 通过 | `check_gateway.py` 实测 `postgres + app + mcp-gateway` 联合启动、OAuth 发现、未授权 `/mcp` 返回 401；暂停 `app` 时 `/readyz` 返回 503 而 `/healthz` 为 200，恢复后 `/readyz` 返回 200 |
| WorkBuddy 5.9.3 连接器工具识别 | ✅ 通过 | 客户端显示 `wenjin` 连接正常，13/13 工具全部启用（未向在线模型发消息） |
| Codex app-server 13 工具 + 跨进程接续 | ✅ 通过 | `check_clients.py` 实测新进程加载 13/13 工具、本机 Qwen 自主选中 `list_projects` → `get_learning_dashboard`、通过工作台启用本机 Qwen 保存画像与练习接续，第二进程完整读回同一项目、画像、版本与原练习题 |
| 真实 `codex exec` + 本机 Qwen 自主调用链路 | ✅ 通过 | 经 Responses `namespace` 扁平化适配后，`codex.exe exec`（0.148.0）针对自然语言“继续我上次的 Python 学习项目…”自主执行 `wenjin.list_projects` 与 `wenjin.get_learning_dashboard`（命中真实项目 ID）并结束轮次 |
| Chrome 工作台按需启动 Qwen 与历史卡片超时恢复 | ✅ 通过 | `check_qwen.cjs` 与 `check_card.cjs` 覆盖按钮启模、保存画像、练习接续、卡片离线快照提示与重连刷新 |
| 自动化回归测试（含真实 Codex OAuth 用例） | ✅ 全通过 | 见下方复测命令，覆盖 Skill 打包、插件仓导出、本地/远程 MCP、OAuth 持久化与撤销、工作台安全、核查周期、文档与打包契约 |

---

## 三、尚未覆盖的边界（留待后续阶段）

1. **宿主在线付费模型实测**：本阶段未向 Codex 云端模型或 WorkBuddy 在线模型（如 Hy4.1 flash）发送学习对话，双端在线模型对 `0.5.2` Skill 的真实触发率仍需你本人在新会话亲自发一句自然语言复核。
2. **公网 HTTPS 部署与真实 WorkBuddy 云端 OAuth 回调**：仍待公网服务器就位后在 4.4 阶段完成。
3. **商店送审元数据完善**：[STORE-SUBMISSION.md](STORE-SUBMISSION.md) 已列出上架清单，正式送审前仍需在 4.3.2 阶段补齐 OpenAI 目录所需的 `author` / `websiteURL` / `supportURL` / `privacyPolicyURL` / `termsOfServiceURL` 以及 WorkBuddy 完整 `connector-meta.json`。
4. **跨会话开放练习 MCP 工具**：目前开放练习的保存/恢复通过本地工作台完成，尚未在共享 MCP 中直接暴露 `save_learning_session` / `resume_learning_session`（规划在 4.3.1）。

---

## 四、复测命令

```powershell
# 1. 代码风格与核心自动化回归（开启真实 Codex OAuth 测试）
.\.venv\Scripts\ruff.exe check wenjin/mcp_http.py wenjin/mcp_oauth.py wenjin/mcp_server.py wenjin/learning/companion.py wenjin/learning/workspace_memory.py wenjin/learning/workspace_server.py integrations/local_qwen.py integrations/run_mcp.py integrations/check_clients.py integrations/check_gateway.py integrations/test_skills.py tests/multi_user/test_companion_mcp.py tests/multi_user/test_mcp_http.py tests/multi_user/test_workspace_learning.py

$env:WENJIN_TEST_CODEX = (Get-ChildItem 'C:\Software\Nodejs' -Recurse -Filter 'codex.exe' | Select-Object -First 1).FullName
.\.venv\Scripts\python.exe -m pytest -q integrations/test_skills.py tests/multi_user/test_companion_mcp.py tests/multi_user/test_mcp_http.py tests/multi_user/test_workspace_learning.py tests/multi_user/test_workspace_quality.py tests/test_packaging_metadata.py tests/capabilities/test_check_cycles.py tests/cli/test_docs_contract.py

# 2. 双端离线接续 + 真实 codex exec 本地 Qwen 自主调用验收
.\.venv\Scripts\python.exe -X utf8 -m integrations.check_clients --codex-exec

# 3. 隔离 Docker 生产网关验收（需本机 Docker 与镜像 guiziwenjin:v26-mcp）
.\.venv\Scripts\python.exe -X utf8 integrations/check_gateway.py
```
