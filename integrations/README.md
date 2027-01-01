# 桂子问津 · WorkBuddy 连接器（v0.7.0）

本目录收敛为 **腾讯 WorkBuddy 官方连接器（路径 B：桂子问津完整版连接器 = 远程 MCP + 内置津津 Skill，服务端零大模型成本）** 的单一发布与验收入口。所有对话、微课堂、圆桌辩论与现场出题均由用户在 WorkBuddy 中选择的宿主模型完成，问津服务端纯程序提供 **22 个共享学习工具 + 6 个快捷引导模板**，完整沉淀学习项目、聊天内独立核查、BKT 知识追踪、错题复习、RSI 策略评估、圆桌结论与微课堂进度。

---

## 一、核心文档索引

| 文档 | 说明 |
| --- | --- |
| [STORE-SUBMISSION.md](STORE-SUBMISSION.md) | **WorkBuddy 连接器一键打包、自动校验与官方上架送审清单** |
| [MCP-HTTP.md](MCP-HTTP.md) | 公网 HTTPS 远程 MCP 网关部署、OAuth 持久化、自助撤销与匿名使用统计 |
| [MCP.md](MCP.md) | 14 个共享工具契约、本地 stdio 开发调试配置与个人记忆导出/迁移 |
| [MCP-PROGRESS.md](MCP-PROGRESS.md) | V26 各阶段开发与验收进度记录 |
| [WORKSPACE.md](WORKSPACE.md) | 本机开发调试可视化工作台（`Open-Study.cmd` / `Open-Wenjin.cmd` / `Open-Demo.cmd`） |

---

## 二、连接器源码结构

- `workbuddy/meta.json`：连接器中英文元数据、示例问题与最低版本要求（`4.24.0`）
- `workbuddy/assets/icon.svg`：桂子问津矢量标识
- `workbuddy/skills/jinjin/SKILL.md`：随连接器一起打包的津津教学指令（含 0 项目冷启动引导、合并确认、14 个工具自动只读感知与网页核查回流）
- `build_workbuddy_connector.py`：一键构建平铺根目录送审包并执行官方规范校验

---

## 三、构建与自动化验收

```powershell
# 1. 服务器未上线前：构建本地模板包（仅预览，禁止上传商店）
.venv\Scripts\python.exe -m integrations.build_workbuddy_connector

# 2. 公网 HTTPS 上线后：一键构建并通过规范校验的 WorkBuddy 正式送审包
.venv\Scripts\python.exe -m integrations.build_workbuddy_connector `
  --mcp-url https://learn.example.org/mcp `
  --site-url https://learn.example.org `
  --support-email support@example.org

# 3. 运行核心自动化测试（连接器打包校验 + MCP 工具 + OAuth 与匿名统计 + 记忆迁移）
.venv\Scripts\python.exe -m pytest -q `
  integrations/test_workbuddy_connector.py `
  tests/multi_user/test_companion_mcp.py `
  tests/multi_user/test_companion_migration.py `
  tests/multi_user/test_mcp_http.py
```
