# Wenjin MCP Server 0.7.0（WorkBuddy 本地调试与工具契约）

正式向用户提供服务请采用 [远程 HTTPS MCP 与 WorkBuddy 云端连接器](MCP-HTTP.md)。以下为无公网服务器时的本机 stdio 调试方式、全部 14 个共享工具契约以及个人学习记录导出/迁移命令。

---

## 一、本机 stdio 配置（仅用于开发调试）

在已安装后端依赖的仓库根目录运行以下命令，生成 WorkBuddy 自定义 MCP 配置片段：

```powershell
$python = (Resolve-Path .venv/Scripts/python.exe).Path
$runner = (Resolve-Path integrations/run_mcp.py).Path
@{mcpServers=@{wenjin=@{type='stdio';command=$python;args=@('-I',$runner)}}} | ConvertTo-Json -Depth 5
```

在 WorkBuddy 打开「专家·技能·连接器」→「连接器」→「自定义连接器」→「添加 MCP」，把 `wenjin` 条目合并到 `mcpServers` 中，保存后核对路径并点击信任。本机开发库默认位于 `~/.wenjin/companion/learning/mastery.sqlite3`（可用 `--home <绝对路径>` 指定隔离目录）。

---

## 二、22 个共享学习工具与 6 个快捷引导模板

| 工具 | 类型 | 功能与边界 |
| --- | --- | --- |
| `list_projects` | 只读 | 列出最近更新的活跃项目（每页 30 条，附带 `space_label` 与云端 `project_url`） |
| `get_next_step` | 只读 | 查询目标、版本、下一步建议、待答状态、复习与最近自述 |
| `get_learning_dashboard` | 只读 | 综合看板：6 级推荐路径 + RSI 当前教学策略 + 断点/微课堂/圆桌概览；支持 `intent="resume"` / `"review"` |
| `get_learning_session` | 只读 | 读取上次陪学 / 我教 AI 保存的教学断点（焦点问题、已给提示、未解疑问与下一步）；有待答题时自动拦截 |
| `get_mistakes` | 只读 | 查询待巩固错题、历史作答与反馈（不含参考答案），有未完成核查时拦截防泄题 |
| `get_check_summary` | 只读 | 分页查询知识点核查状态、独立证据缺口、帮助状态、阶段与复习时间 |
| `get_diagnosis` | 只读 | 查询 V25 的 BKT 样本、掌握估计与支持信息（无样本时不推断掌握） |
| `get_strategy_report` | 只读 | 查询 RSI 教学策略分配、交付次数、各策略臂的独立核查/延迟复习效果与 5 个封闭教学模板 |
| `get_roundtables` | 只读 | 查询已保存的圆桌研讨结论卡与官方 4 席位（举例/质疑/边界/迁移）及津津主持规范 |
| `create_project` | 写入 | 创建含 1–7 个知识点的学习项目（需 `confirmed=true` 与 `request_id` 幂等） |
| `confirm_goal` | 写入 | 按最新 `revision` 确认理解、应用或迁移目标契约 |
| `update_learning_profile` | 写入 | 按最新 `revision` 更新已有基础、讲解偏好或可用时间（不计入掌握度） |
| `save_learning_note` | 写入 | 按最新 `revision` 保存计划、监控、反思或调整自述 |
| `save_learning_session` | 写入 | 按最新 `revision` 保存教学接续断点（绝不计入成绩或掌握度） |
| `clear_learning_session` | 写入 | 按知识点或 `clear_all=true` 清理教学断点（保留正式成绩与画像） |
| `start_check` | 写入 | 经确认在聊天内登记一道全新核查题（校验防重题、未提前顶替复习并开启防泄题保护） |
| `submit_check` | 写入 | 学生回复答案后直接结算：客观题后端确定性判分、开放题接收宿主结构化评估，有提示强制非独立，原子更新 BKT、错题、延迟复习与 RSI |
| `abandon_check` | 写入 | 经确认放弃当前未完成核查题，解除待答锁定（不计为掌握） |
| `record_strategy_exposure` | 写入 | 登记本次按 RSI 分配策略的真实教学交付；可选开启策略对照试用或发起候选策略 |
| `save_roundtable` | 写入 | 经确认归档轻量化圆桌研讨结论卡（2–3 封闭席位 + 学生观点，严格不污染 BKT/RSI） |
| `save_classroom_plan` | 写入 | 经确认创建对话式微课堂三段式大纲（强校验包含 `slide` / `whiteboard` / `quiz`） |
| `update_classroom_progress` | 写入 | 记录微课堂已完成页码与随堂练习摘要用于跨会话接续（不替代正式核查） |

- 本地 stdio 调试模式额外提供 `open_workspace`（只读工作台）与 `open_learning_session`（经确认可回写工作台）。
- 服务端同时注册 6 个 MCP Prompts 快捷引导模板：`start-learning`、`resume-learning`、`review-mistakes`、`teach-ai`、`roundtable`、`micro-classroom`。
- 除 `submit_check`（学生在已确认开启的核查题上直接回复作答即提交）外，所有写入工具均强制要求布尔值 `confirmed=true` 与乐观锁校验；聊天讨论、圆桌与微课堂绝不替代正式独立核查证据。

---

## 三、个人学习记录导出与本地迁移至云端

如需将本机开发库中的单个学习项目导出为档案，或显式迁入已部署的问津云端账号（单事务调用 `POST /api/mastery-paths/companion/import_learning_memory`，默认干跑预览，加 `--confirm` 才写入，不伪造掌握度）：

```powershell
# 导出为 Markdown 个人学习档案（或 --format json）
.venv/Scripts/python.exe -m wenjin.learning.companion_migration export --project-id <项目ID> --format markdown --output study-export.md

# 预览将本机项目迁移到问津云端账号（确认无误后加 --confirm 执行，支持幂等防重）
$env:WENJIN_MCP_TOKEN = '<你的登录令牌>'
.venv/Scripts/python.exe -m wenjin.learning.companion_migration migrate --project-id <项目ID> --target-api https://<域名>
```

---

## 四、自动化复测

```powershell
.venv/Scripts/python.exe -m pytest -q tests/multi_user/test_companion_mcp.py tests/multi_user/test_companion_migration.py integrations/test_workbuddy_connector.py
```
