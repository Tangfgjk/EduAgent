# 4.2.0 · 问津学习卡片实测

4.3.0 复测时，WorkBuddy 5.9.3 的历史对话中可见卡片，点击诊断后未收到实时结果。新版增加历史快照标识与失败提示，测试桥通过，原生历史会话仍需复验。详见[验收记录](ACCEPTANCE-430.md)。

2026 年 12 月 26 日，Windows 本地 stdio。使用 WorkBuddy 创建的「Python 基础语法学习项目」。四个知识点为变量、条件判断、循环和函数。测试前后均为版本 1，目标程度待确认，无待答题，建议先学变量。尚无正式答题证据，不能据此判断掌握程度。

## 结论

问津可以通过 MCP 提供可交互卡片。两个桌面端尚未同时通过原生界面验收。无需等待公网部署即可继续本地体验开发。

| 测试环境 | 实际观察 | 验收范围 |
| --- | --- | --- |
| WorkBuddy Windows 5.9.3，Hy4.1 flash | 两条授权消息都触发了 `get_check_summary` 和 `resources/read`。第二条还触发了 `get_diagnosis` 查询变量。展开执行记录后聊天区仍只有文字。 | 摘要、资源读取和诊断通过。没有可点击卡片，诊断由对话发起。 |
| Codex 桌面 26.1218.6710.0 附带的 app-server 0.180.0-alpha.5.1 | 隔离实例发现 8 个工具，工具定义和返回结果都带卡片 URI，可读到对应 HTML。当前会话原有连接仍是旧版服务。 | 真实 MCP 通道通过。未验收 Codex 桌面聊天区。该构建的 `features list` 显示 `enable_mcp_apps` 处于开发中且关闭，未更改设置。 |
| Chrome 沙箱 iframe 与 Codex app-server | 560 像素宽展示四项，点击刷新重新读取摘要，诊断变量，切到 340 像素宽后选择函数并重新诊断。 | 按钮通过测试宿主调用真实 MCP。界面由 Chrome 渲染。 |
| 离线预览 | 按顺序选择四项、查看各自诊断并重载，均通过。 | 仅回放本次快照，打开文件不调用模型或学习库。 |

工具调用成功只能证明数据可读。客户端读取 HTML 后，还要创建视图、完成 `ui/initialize`、交付工具结果并转发按钮请求。应以聊天区看得到卡片且实际点击能触发对应查询作为原生验收条件。以上观察只适用于本次版本、配置和连接方式。

## 实现边界

- [服务端](../wenjin/mcp_server.py) 给已有的 `get_check_summary` 声明 `_meta.ui.resourceUri`，同时提供兼容字段 `openai/outputTemplate`。保留 JSON 文本和结构化结果。原有 8 个工具不变。
- [静态卡片](../wenjin/learning/project-card.html) 通过 `ui://wenjin/project-card-v1.html` 返回，类型为 `text/html;profile=mcp-app`，约 11 KB。资源不包含用户数据，不加载外部脚本。消息仅来自父窗口，数据按文本插入。交互参照 [MCP Apps 官方指南](https://modelcontextprotocol.io/extensions/apps/build)。
- [学习服务](../wenjin/learning/companion.py) 复用 V25 的目标、下一步策略、核查状态和证据。刷新与翻页查询摘要，选中知识点后按需查询诊断。诊断版本变化时提示先刷新。卡片没有创建项目、提交答案或修改进度入口。
- 测试在本地完成，未验证公网 HTTPS、远程卡片、商店分发。WorkBuddy 共使用两条在线消息。Codex 探针不发送模型请求。

## 复测

在仓库根目录运行。使用已安装项目依赖的 `.venv`、`web/node_modules/playwright`、Chrome 和支持下列 MCP 方法的 Codex 可执行文件。先通过本机 `list_projects` 查到项目 ID。

```powershell
$env:WENJIN_TEST_CODEX = (Get-Command codex.exe).Source
$env:WENJIN_BROWSER = 'chrome'
node integrations/check_card.cjs <本地项目ID> --snapshot
.venv/Scripts/python.exe -m pytest -q tests/multi_user/test_companion_mcp.py tests/multi_user/test_mcp_http.py integrations/test_skills.py tests/test_packaging_metadata.py
```

[测试脚本](check_card.cjs) 使用临时 Codex 配置，通过 `mcpServerStatus/list`、`mcpServer/resource/read` 和 `mcpServer/tool/call` 联调。测试宿主只允许指定项目的摘要和当前页知识点的诊断。截图保存在 `artifacts/card-preview/`。可选参数 `--snapshot` 会额外查询每个知识点并生成 `preview.html`，仅适用于单页项目（最多 20 项）。本地文件含项目数据，请勿随代码分发。此次回归测试 37 项通过，含本地 Codex OAuth 用例。

## 后续建议

1. 4.2.1 优先让两个客户端都能打开同一张轻量网页，继续保留对话摘要。先在本机验证实时刷新、诊断、链接失效和访问隔离，不将长期凭证放进链接。
2. 客户端升级或重新连接服务后，在新会话请求“请调用 wenjin 的 get_check_summary 展示 Python 基础语法学习项目进度，只读，不要生成 HTML”。出现卡片后，直接点刷新和函数诊断，记录界面和工具事件是否一致。原生交互通过后再按客户端启用。
