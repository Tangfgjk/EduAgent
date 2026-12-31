# Wenjin MCP Server 0.5.4

希望试用者免装 Python 和后端时，请先看[远程 MCP 与网页授权](MCP-HTTP.md)。以下为本地 stdio 方案。

Codex 和 WorkBuddy 各启动一个本地 stdio 子进程。默认使用同一系统用户的专用学习库，双方通过 V25 的事务和版本号共享记录。默认不监听端口，首次打开[学习工作台](WORKSPACE.md)才在 127.0.0.1 启动临时服务。默认不加载模型。已准备本机模型的源码版可在可回写工作台点击「启用本机 Qwen」，工作台连续 15 分钟无请求后释放模型。宿主发送聊天消息时仍适用宿主的用量规则。

## 试用

1. 在 Codex 新会话输入“$jinjin 用 wenjin 列出我的本地项目。我要学代数，先帮我拟一个包含代入法和消元法的项目，等我确认再创建。”
2. 确认名称、目标和知识点后，选择“独立应用”。如果希望保留进度，明确要求保存一条反思，例如“代入负数时容易忘记括号，下次先检查符号。”
3. 在 WorkBuddy 新任务选择 jinjin，输入“请用 wenjin 接续代数，告诉我上次的反思、下一步和还缺哪些独立证据。”两个客户端也可以反过来使用。
4. 若返回项目为空，先看结果中的 space。local 和 web 是两套独立数据，切换时不会复制资料。客户端只会看到已配置的那个空间。

## 本地配置

在已安装 V25 后端依赖的源码仓库根目录运行。安装或更新 [jinjin 技能](README.md) 后再打开新会话。本地服务器依赖后端 Python 环境，单独发送 Skill ZIP 无法替代运行环境。移动项目或虚拟环境后需更新路径。

```powershell
$python = (Resolve-Path .venv/Scripts/python.exe).Path
$runner = (Resolve-Path integrations/run_mcp.py).Path
codex mcp add wenjin -- $python -I $runner
codex mcp get wenjin
@{mcpServers=@{wenjin=@{type='stdio';command=$python;args=@('-I',$runner)}}} | ConvertTo-Json -Depth 5
```

最后一行输出供 WorkBuddy 使用的 JSON。5.9.3 中打开「专家·技能·连接器」→「连接器」→「自定义连接器」→「添加 MCP」。只把 wenjin 条目合并到已有的 mcpServers 中，保存后核对程序路径并亲自确认信任。新版本地服务提供 13 个工具。若只有 10 个或更少，重新连接本地服务并打开新会话。

默认数据文件为 `~/.wenjin/companion/learning/mastery.sqlite3`。可在启动参数末尾添加 `--home` 和专用目录的绝对路径。请勿指定 Web 用户的原始数据库目录。共享同一操作系统账号的人都能使用默认学习库，多人环境应使用不同的系统账号或下面的认证模式。

移除时执行 `codex mcp remove wenjin`，并在 WorkBuddy 的 MCP 管理页只移除 wenjin。移除连接不会删除学习库。

## Web 账号模式

此模式要求部署包含本次改动的问津 API，开启身份认证，客户端仍通过 stdio 调用。启动参数示例为 `--api http://127.0.0.1:8001 --web http://127.0.0.1:3782`。实际端口以部署为准，非回环地址要求 HTTPS。通过受控进程环境向子进程传递当前用户有效的 `WENJIN_MCP_TOKEN`。该值使用现有问津 Bearer 登录凭据，有账户权限，请勿写进聊天、命令行参数、公开配置或仓库。授权过期需由部署方更新。

适配器只请求 `POST /api/mastery-paths/companion/{operation}`。沿用问津身份认证和工作空间，拒绝未认证或关闭认证的请求。工具参数不能指定账号、数据库路径、目标服务器或任意 URL。Web 失败不会回退为本机写入。启用 --web 后，核查工具返回问津网页入口，需在浏览器登录同一账号。

## 工具与边界

| 操作 | 结果 |
| --- | --- |
| list_projects | 最近更新的活跃项目，每页 30 条，offset 从 0 开始 |
| open_workspace | 仅本地 stdio。传 project_id，返回单项目只读网页入口，10 分钟内限首次打开 |
| open_learning_session | 本地 stdio 写权限工具。明确同意后传 project_id、confirmed=true，返回可核查和回写的单项目工作台入口，10 分钟内限首次打开。本人在页面登记和提交，不要预先调用 start_check |
| create_project | 创建一个含 1 至 7 个知识点的项目。建项目与确认目标分别执行 |
| get_next_step | 目标、版本、学习建议、待答状态、复习及最后一条学习者自述 |
| get_learning_dashboard | 默认按学习路径推荐。传 `intent="resume"` 接续最新有效断点或本机书签，传 `intent="review"` 只列复习和错题。待答核查优先 |
| get_learning_session | 查询并恢复上次跨端陪学/我教 AI 的教学断点（含焦点问题、提示次数、未解疑问与下一步）；有待答题时自动拦截 |
| save_learning_session | 经明确确认按 revision 保存当前跨端教学断点（本地与云端均支持），绝不计入成绩或掌握度 |
| clear_learning_session | 经明确确认按 revision 清理指定知识点或全部教学断点，同时清理相应本机练习书签。保留正式成绩与学习画像 |
| get_mistakes | 查询错题、已交作答和反馈，有未完成核查时暂停返回明细 |
| update_learning_profile | 携带最新 revision 更新已确认的画像，不计成绩 |
| confirm_goal | 按最新 revision 确认理解、应用或迁移目标 |
| save_learning_note | 按 revision 保存计划、监控、反思或调整，记为学习者自述 |
| get_check_summary | 每页 20 个知识点，含独立证据缺口、帮助状态、阶段和复习时间 |
| get_diagnosis | V25 的 BKT 样本、估计、近期表现及支持信息。没有样本时不推断掌握 |
| start_check | 开启或恢复一轮核查，保留未完成题目，不接受分数或答卷 |

七个共享写操作和本地 open_learning_session 均要求 confirmed 为布尔值 true。该字段是客户端声明，无法单独证明学习者本人操作。请保留客户端的写入审批。创建、目标、学习记录和跨端教学接续的 request_id 使用 8 至 100 位字母、数字、下划线或连字符，重试时沿用。目标和笔记遇到版本冲突后先重新读项目，再让学习者核实。学习记录与目标文字会发给当前宿主，避免记录个人敏感信息。

## 个人学习记录导出与本地迁移至云端

0.5.4 起，云端需同步升级。登录后迁移命令一次调用 `POST /api/mastery-paths/companion/import_learning_memory`。该接口不在 MCP 工具列表中。旧服务返回 404 时先升级服务，禁止退回分步写入。

同一目标空间中，同一迁移编号和内容只创建一个项目。重试返回首次回执，当前版本需重新读取。内容变化或同编号旧项目缺少回执时返回 409。先核对目标项目，确实要创建另一份副本时才指定新的 `--migration-id`。迁移保留三项画像、最近 20 条自述、有效教学断点和原始记录时间。本机练习原题、正式成绩和掌握证据不随包迁入。

支持显式导出或迁移单个本地项目（默认干跑预览，传 `--confirm` 才写入；绝不自动合并，也不把本地成绩伪造为云端掌握度）：

```powershell
# 导出为 Markdown 个人学习档案（或 --format json）
.venv/Scripts/python.exe -m wenjin.learning.companion_migration export --project-id <项目ID> --format markdown --output study-export.md

# 预览将本机项目迁移到已登录的问津云端账号（加 --confirm 正式执行，幂等防重复）
$env:WENJIN_MCP_TOKEN = '<你的登录令牌>'
.venv/Scripts/python.exe -m wenjin.learning.companion_migration migrate --project-id <项目ID> --target-api https://<域名>
```

正式判分由 V25 原有答题流程完成。聊天回复不会生成正式作答证据。纯本地模式支持在[工作台](WORKSPACE.md)提交受支持的核查题，Web 账号模式通过 check_url 在问津网页提交。项目、反思和目标等数据不会在两种模式间自动合并。

## 复测

```powershell
python -m pytest -q tests/multi_user/test_companion_mcp.py integrations/test_skills.py
```

测试使用真实 stdio 进程、临时学习库、内存 MCP 客户端和本地 FastAPI 测试应用。覆盖重复写入、错误参数、未授权、两名学生隔离、待答保护、V25 正式判分后读取诊断、延迟复习和提前核查拦截。

本机另外验证了 Codex 的工具调用、模拟模型调用和 WorkBuddy 5.9.3 的连接状态。跨端数据测试由 Codex 创建项目，独立 MCP 客户端按 WorkBuddy 的程序配置写入反思，再由 Codex 读取。两端均指向临时目录，未向 WorkBuddy 在线模型发送消息。
