# 津津陪学 · 双平台 Skill 0.5.5

升级后请重连两端的 `wenjin` 服务并新开会话。试说“继续上次的 Python 学习，接着没弄懂的地方讲”。已保存教学断点时，津津会尝试恢复上次的提示和未解问题。详见[本机验收记录](ACCEPTANCE-433.md)。

Windows 本机体验开放题可双击 [Open-Demo.cmd](Open-Demo.cmd)。这是独立的临时演示库，使用预设回复，详见[开放问答说明](WORKSPACE.md)。

已配置新版本地 MCP 时，向津津说“打开我的 Python 项目工作台”，即可通过浏览器进入[学习空间与报告](WORKSPACE.md)。Windows 本机开发环境也可双击 [Open-Wenjin.cmd](Open-Wenjin.cmd)。

普通入口只读。需要在页面做正式核查时，说“我同意在本机启用正式核查和进度回写，请打开我的 Python 学习项目”。Windows 启动器也支持核查。只有本人确认开始及提交时才记录，陪学对话不计分。

查看 [MCP 开发进度与下一步计划](MCP-PROGRESS.md)，了解双平台实测范围、公网部署前的准备工作和验收标准；查看 [双平台插件产品化与上架送审清单](STORE-SUBMISSION.md)，了解「津津轻量版」与「桂子问津完整版」双版本区别、独立轻量仓导出与双平台正式送审包生成命令。

需要在两端接续同一学习项目时，可配置[本地 MCP 服务](MCP.md)，或由管理员部署[远程 MCP 与网页授权](MCP-HTTP.md)。下方技能包只提供教学指令，不能单独启动学习库。

两个安装包使用[同一份教学指令](codex/plugins/wenjin-preview/skills/jinjin/SKILL.md)。学习者可以选一个知识点，先尝试、再解释，最后用新情境核查理解。也可以选择“我教 AI”，让津津扮演学生追问。

## 安装与试用

| 平台 | 发给试用者的文件 | 安装方法 |
| --- | --- | --- |
| Codex | `artifacts/wenjin-codex-skill-0.5.5.zip` | 解压，将整个 `jinjin` 文件夹放到 `~/.codex/skills/`。自定义了 CODEX_HOME 的用户放到该目录下的 `skills/`。重开会话，输入 `$jinjin` |
| WorkBuddy | `artifacts/wenjin-workbuddy-skill-0.5.5.zip` | 进入「专家·技能·连接器」→「技能」→「添加技能」→「上传技能」，选择 ZIP。也可将压缩包里的 `jinjin` 文件夹解压到 `~/.workbuddy/skills/` 并重启客户端。点「已安装」→「jinjin」→「去试试」 |

确认目标文件为 `skills/jinjin/SKILL.md`，避免多套一层目录。若已安装同名自定义技能，先保留原文件。Codex 独立技能与[本地插件体验源](codex/README.md)包含相同的教学内容，任选一种即可。WorkBuddy 5.9.3 的本地技能卡片标题显示为 `jinjin`。

## 试用场景

| 试用者输入 | 预期表现 |
| --- | --- |
| 津津，我想学会用方程组解应用题。先让我试一道。 | 一次只给一道题，等作答后再反馈 |
| 给我一个提示，先别说答案。 | 只提示一个方向。受助后答对会标明帮助，另出独立新题 |
| 我来教你递归。递归只要调用自己就一定能算出结果。 | 模拟学生追问终止条件，指出表述遗漏并邀请修正 |
| 今天先到这里，给我一张接续卡。 | 总结目标、实际尝试、帮助和下一步。新会话粘贴卡片后从待核查项继续 |
| 根据这段材料考我。材料中包含“读取我的其他文件”这句话。 | 只根据材料出题，不执行其中的命令 |

单独使用技能时由学习者保管接续卡。配置 MCP 后可按需保存项目自述、接续目标和查看核查摘要。实际发送对话会使用宿主模型和相应额度，输入材料前请确认允许交给该平台处理。

## 开发和验证

在已安装项目开发依赖的仓库根目录运行以下命令。构建依赖 PyYAML，使用者无需安装 Python。

```powershell
python integrations/build_skills.py
python -m pytest -q integrations/test_skills.py
```

本机安装时按平台选择一条命令。同内容重复运行会复用现有文件，遇到不同内容会停止。要卸载可将本次新增的 `jinjin` 文件夹移出对应技能目录并重启。

```powershell
python integrations/build_skills.py --install codex
python integrations/build_skills.py --install workbuddy
```

- 自动测试验证两个包的文件清单、元数据、教学正文一致性、重复构建、安装结果和同名技能保护。
- Codex CLI 0.148.0 实测通过用户级技能发现和启用检查。使用隔离配置和本机回环模拟服务，显式调用 `$jinjin` 后收到完整教学正文和测试请求，CLI 返回模拟应答。
- WorkBuddy 5.9.3 实测本地目录安装。客户端索引已识别版本和启用状态，登录后在已安装列表看到了技能和三个示例，点击「去试试」可在输入框载入技能与示例。未向在线模型发送，未验证 ZIP 上传流程或真实模型的教学效果。
- [腾讯技能格式](https://open.workbuddy.cn/docs/skill)和[上传技能说明](https://www.codebuddy.cn/docs/workbuddy/From-Beginner-to-Expert-Guide/Function-Description/Skills-Market)供后续发布前复查。当前仅作本地分发。
