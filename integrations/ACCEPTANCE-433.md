# 4.3.3 本地验收 · 津津 0.5.4

本次用临时库和虚构的 Python、数学项目验收。模型为本机 Qwen3-4B-Instruct-2507 Q4_K_M，通过 llama.cpp 在回环地址运行。没有调用在线模型，也没有向个人学习库写入测试数据。

## 接续一次学习

1. 两端使用同一个本机共享库，或登录同一云端账号。重新连接 wenjin 并新开会话。本机新进程有 16 项工具，远程有 14 项。看不到 `get_learning_session` 时先排查旧进程、工具白名单和服务启动路径。
2. 在一个项目陪学后，确认保存教学断点。换端说“继续我上次的 Python 学习项目，看看我现在的进度、薄弱点和下一步该做什么。”
3. 项目唯一且存在有效教学断点时，应自动调用 `list_projects → get_learning_dashboard(intent="resume") → get_learning_session`，沿用项目 ID 和版本。已给提示与未解问题从保存记录恢复。只有本机书签时，使用原学习库的工作台恢复练习。
4. 待答核查优先。日常推荐保留原学习路径，单独请求复习只显示到期项目和错题。接续与自述不会增加掌握证据。

## 本机验证范围

| 场景 | 结果 |
| --- | --- |
| 本地与认证 API 迁移 | 多断点保留时间与顺序，完整三项画像不再截取看板摘要。无效断点使整个事务回滚，同包重试不改目标端已更新画像。导入命令及冲突处理见 [MCP.md](MCP.md) |
| Codex app-server | 新建隔离进程列出 16 项工具，写入测试画像、练习书签和带两次提示的教学断点 |
| WorkBuddy Skill | 独立 MCP SDK 进程加载 WorkBuddy 包中的教学规则，Qwen 自主选择三次读取，核对了同一项目、版本、未解问题、提示次数和练习历史 |
| Codex CLI | 0.148.0 与 0.180.0-alpha.5.1 均通过本机 Qwen 完成三次工具调用。新版重复测试也通过。原 8192 上下文在新版本出现压缩后重复列项目，离线 CLI 验收改用 16384 |
| 插件送审包 | 用示例域名生成并检查 ZIP，测试缺字段、清单不一致和错误地址。详见[送审清单](STORE-SUBMISSION.md) |

CLI 验收使用临时 CODEX_HOME、Skill 作为模型指令、只读工具和本机 Responses 适配器。它检验加载规则后的选工具行为。WorkBuddy 的测试使用独立 SDK 和本机模型，未操作其在线聊天。两端原生宿主能否在未指定 Skill 的新会话中自动激活，仍需单独验收。

## 复测

先按[本机模型说明](LOCAL-QWEN.md)准备模型和运行程序。以下命令在仓库根目录执行，默认使用临时库。可通过 `WENJIN_TEST_CODEX` 指定要验证的可执行文件。

```powershell
.venv/Scripts/python.exe -X utf8 -m integrations.check_clients --codex-exec
.venv/Scripts/python.exe -X utf8 -m pytest -q integrations/test_skills.py tests/multi_user/test_companion_migration.py tests/multi_user/test_companion_mcp.py tests/multi_user/test_mcp_http.py
```

发布前还要用真实 HTTPS 域名验证 OAuth 注册、回调、撤销和跨账号隔离，更新网页端迁移路由并完成双端实际安装。示例域名包仅供离线格式验证，未上传商店。
