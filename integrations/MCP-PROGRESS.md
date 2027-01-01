# 问津 MCP 开发进度与下一步计划

2027 年 1 月 2 日 · V26 阶段记录 · WorkBuddy 连接器 0.7.0

**方案 A 聊天内核查闭环 + RSI 策略评估 + 轻量化圆桌研讨 + 对话式微课堂（v0.7.0）全部完成本地开发与回归。** 全程 100% 使用用户在 WorkBuddy 中选择的宿主模型，服务端零大模型部署：
- **聊天内正式核查闭环**：升级 `start_check` 支持登记全新核查题（防重题、防提前顶替延迟复习、开启待答防泄题），新增 `submit_check`（客观题后端确定性判分 / 开放题接收宿主结构化评估，有提示强制非独立，后端掐表并原子更新 BKT、错题本、SRS 延迟复习与 `check_cycles`）与安全逃生阀 `abandon_check`；
- **RSI 策略评估**：`get_learning_dashboard` 自动下发当前分配教学策略，新增 `record_strategy_exposure` 与 `get_strategy_report` 复用 [strategy_effects.py](../wenjin/learning/strategy_effects.py) 完成曝光登记与策略臂效果统计；
- **轻量化圆桌研讨 & 对话式微课堂**：新增 `save_roundtable` / `get_roundtables`（复用官方 4 封闭立场席位，严格隔离 BKT/RSI）与 `save_classroom_plan` / `update_classroom_progress`（强校验 `slide` / `whiteboard` / `quiz` 三段式大纲，跨会话接续进度），新增 `roundtable` 与 `micro-classroom` 两个 MCP 引导模板（共 22 个共享工具 + 6 个快捷模板）。

**产品路线正式收敛（v0.6.0）：聚焦腾讯 WorkBuddy 路径 B「桂子问津完整版连接器」（远程 MCP + 内置津津 Skill）。** 为确保学习记录与匿名运营数据完整回收、避免维护多平台冗余分发包，已彻底移除 Codex 插件源/离线 CLI 适配及独立纯 Skill 轻量版打包脚本，将连接器源码收拢至 [integrations/workbuddy/](workbuddy/) 并由 [build_workbuddy_connector.py](build_workbuddy_connector.py) 统一构建和校验平铺根目录送审包（`wenjin-workbuddy-connector-0.6.0.zip`），同时生产模板 [mcp.env.example](../deploy/wenjin/mcp.env.example) 收紧为仅开启 WorkBuddy 云端 OAuth（关闭回环回调）。详见 [README.md](README.md) 与 [STORE-SUBMISSION.md](STORE-SUBMISSION.md)。

**4.3.4 新手引导、OAuth 无缝回跳与匿名使用统计已完成本地开发与回归。** 打通 `/consent` 与 `/connections` 未登录态经 `/login?next=...`、`/register?next=...` 完成登录/注册后自动跳回授权页（登录页与注册页对网关路由启用整页导航，彻底消除“手动切标签刷新”的断点），并在授权页明确披露聊天原文不自动上传与匿名统计边界；在 [mcp_server.py](../wenjin/mcp_server.py) 注册 4 个 MCP 引导模板（`start-learning`、`resume-learning`、`review-mistakes`、`teach-ai`），[SKILL.md](workbuddy/skills/jinjin/SKILL.md) 补齐 0 项目冷启动欢迎引导、新建项目合并确认与网页核查回流提示；在 [mcp_oauth.py](../wenjin/mcp_oauth.py) / [mcp_http.py](../wenjin/mcp_http.py) 落地不含任何正文与明文账号的匿名接口统计与 `--usage-summary` 运维汇总命令。

**4.3.3 本地验收**　[迁移、跨端接续、Codex 兼容与送审包检查](ACCEPTANCE-433.md)。旧 MCP 进程需重连。公网 OAuth、线上宿主模型与商店审核仍待独立验收。

**4.3.2 插件产品化与双平台正式送审包已完成开发与自动校验。** 明确区分「津津轻量版（纯技能，零服务器）」与「桂子问津完整版（远程 MCP + OAuth）」双版本矩阵；升级 [独立轻量插件仓导出器](export_plugin_repo.py) 与基础清单（补齐 `author`、`developerName`、`capabilities`、矢量图标 `wenjin.svg`、`TERMS.md`、`SUPPORT.md`），带 `--mcp-url` 导出时自动产出并通过规则校验的 **OpenAI 官方插件目录平铺送审包**（`wenjin-openai-plugin-0.5.3.zip`，含标准 `plugin.json` + `.codex-plugin/plugin.json` + `mcp.json`）和 **WorkBuddy 连接器平铺送审包**（`wenjin-workbuddy-connector-0.5.3.zip`，根目录直出 `connector-meta.json` + 单服务 `mcp.json` + `icon.svg` + `skills/jinjin/SKILL.md`），详见 [双平台插件产品化与上架送审清单](STORE-SUBMISSION.md)。

**4.3.1 统一学习空间与跨端教学接续已完成本地开发与回归。** 新增共享 MCP 工具 `get_learning_session`、`save_learning_session`、`clear_learning_session`（共享工具升至 14 个，本机 stdio 共 16 个），支持在 Codex、WorkBuddy 与云端账号间直接保存、恢复和清理陪学/我教 AI 断点（带范围与资料版本失效校验、待答拦截和严格证据隔离）；MCP 返回统一附带 `space_label` 与云端 `project_url`；新增 [个人学习记录导出与迁移工具](../wenjin/learning/companion_migration.py)，支持 JSON/Markdown 个人档案导出及带确认、幂等的本地→云端项目迁移（不伪造掌握度）。

**4.3.0 工程修复与本机验收**　[验收范围、使用方式与未通过项目](ACCEPTANCE-430.md)。已修复生产模板网关寻址，增加就绪检查、共享库选择与模型按需启动。下方为历史阶段记录，旧版“已全部完成本地验证”的表述不能作为公网部署和宿主在线模型已验收的依据。

**4.1、远程能力对齐、独立轻量分发导出与网关生产加固已全部完成本地验证。** 新增 `get_learning_dashboard`、`get_mistakes` 与 `update_learning_profile`（共享 MCP 工具升至 11 个，本机 stdio 共 13 个），将目标、画像、错题待办、到期复习与自适应路径全面反哺给本地和远程客户端；双平台 Skill 升级至 `0.5.1` 支持自然语言自主只读调度；新增 [独立轻量插件仓导出器](export_plugin_repo.py)（< 50 KB）与 [商店送审清单](STORE-SUBMISSION.md)；远程网关 [mcp_oauth.py](../wenjin/mcp_oauth.py) / [mcp_http.py](../wenjin/mcp_http.py) 新增加密 SQLite 授权持久化、`/connections` 自助撤销页、`/healthz` 健康检查以及 [compose.production.yaml](../deploy/wenjin/compose.production.yaml) 的可选 `mcp-gateway` 服务配置。

**4.2.6 已在本机工作台完成跨会话接续、项目画像、自适应推荐和错题复习。** [长期学习与复测记录](LOCAL-MEMORY.md)包含独立长期库和已有 MCP 项目的入口。离线 Qwen 四次会话、Chrome 桌面与窄屏流程、152 项相关回归均通过。到期切换使用模拟时钟验证，下一步建议做跨天跟踪和更多学科的独立复测。

**4.2.5 已完成等价表达核对、参考解答复核和多轮陪学。** 本机 Qwen 在 48 份已用于调试的固定答卷上全部匹配标签，参考解答正反对照 8/8，147 项本地回归通过。详见[教学与判分复测](LOCAL-QUALITY.md)。下一步建议使用独立教师标注的全新题集，单独检查反馈中的事实、提示强度和长对话一致性。

**4.2.4 已完成本机 Qwen 接入和小样本实测。** [体验与评测记录](LOCAL-QWEN.md)包含离线启动器和八科测试方法。固定答卷分类符合预设标签的数量由 7/32 提升到 30/32。统计和机会成本的两类计算题已改为程序核算参考答案。下一步应扩大独立标注题集，重点覆盖等价解法、单位换算、反馈事实错误和不同知识点的迁移题。此阶段验证的是本地浏览器工作台。

**4.2.3 已接入跨学科开放问答和 V25 语义评估。** [演示入口与复测说明](WORKSPACE.md)涵盖五个样例、部分正确、低置信度补答、异常恢复和学习记录。125 项测试通过，浏览器用隔离库和本地模拟接口验证。真实模型的出题准确性和评分一致性仍需单独评估。

**4.2.2 已接入陪学、动态出题和正式核查。** 本地第 10 个工具 open_learning_session 按明确授权提供可回写的工作台。真实 Codex app-server 和 Chrome 在临时项目中读回了独立答对、知识追踪样本和延迟复习时间。详见[学习工作台说明](WORKSPACE.md)。未使用付费推理，未向 WorkBuddy 在线模型发送测试消息。

**4.2.1 已实现[本机学习工作台](WORKSPACE.md)。** 本地 stdio 增加第 9 个工具 open_workspace，远程模式仍保留原 8 项。Codex app-server 与真实浏览器已完成联调。下文记录先前版本的验收范围，WorkBuddy 新版入口仍待桌面会话验证。

本地交互实验见 [4.2.0 学习卡片实测与复现步骤](MCP-APPS.md)。已在隔离浏览器中通过 Codex 调用真实工具，WorkBuddy 桌面聊天区仍显示文字。双端原生卡片尚未通过验收。

**已完成前三阶段的本地开发和验证。** Codex 已在本机通过 OAuth 创建项目，问津 Web API 能读回同一项目。WorkBuddy 已识别本地服务，远程授权通过了模拟测试。目前没有可用的公网服务器，第四阶段尚未部署，也未提交商店审核。

## 01  用户现在能做什么

目标是让学习者安装轻量入口、登录问津，就能在 Codex 和 WorkBuddy 之间接续学习，免去下载整个 V25 仓库和配置后端的步骤。现阶段可以先分发教学体验包，跨设备接续仍需部署服务。

### 三种使用方式

| 方式 | 用户能做什么 | 使用条件和数据位置 |
| --- | --- | --- |
| 津津 Skill | 练习、分步提示、“我教 AI”、生成接续卡 | 安装技能即可体验。未连接 MCP 时，由用户自行保管接续卡。 |
| 本地 MCP | 保存目标、反思和进度，在同一台电脑接续 | 需要本地 Python 环境。两个客户端需使用同一系统账号及学习库。 |
| 远程 MCP | 登录问津，读取或更新账号内的学习项目 | 已通过本机回环验证。需要管理员提供 HTTPS 入口后才能对外试用。 |

### 分阶段进展

| 阶段 | 状态 | 交付结果 |
| --- | --- | --- |
| 1　双平台 Skill | 已本地验证 | 两端共享教学指令，已生成两个技能包及 Codex 本地插件源。 |
| 2　本地 MCP | 已本地验证 | 通过 stdio 接入 V25，提供 4 个读工具和 4 个写工具。 |
| 3　远程授权 | 已在本机验证 | 实现 Streamable HTTP、动态注册、网页授权、令牌刷新和撤销。 |
| 4　公网联调 | 等待服务器 | 验证 HTTPS、反向代理、两个真实客户端和同账号跨端接续。 |
| 5　公开分发 | 尚未提交 | 准备平台安装包、隐私说明及审核材料，分别验证搜索和安装。 |

### 当前可以发给试用者的内容

构建目录 `artifacts/` 中有三个 ZIP。两个技能包各约 3 KB，Codex 本地插件源约 10 KB。它们只提供教学入口，不包含问津后端、数据库或模型。安装本地源后可在该源内查找插件，公众暂时无法在官方商店搜索到问津。

## 02  工具能力与验收证据

津津负责教学方式，MCP 负责读写学习项目，V25 负责正式作答、判分与知识追踪。独立核查必须保留原有作答证据，聊天回复和反思笔记不能当作成绩。

### 8 个学习工具

| 学习环节 | 读取工具 | 写入工具 |
| --- | --- | --- |
| 项目 | `list_projects` 列出活跃项目 | `create_project` 按目标和知识点建项目 |
| 目标 | `get_next_step` 查看目标、反思与建议 | `confirm_goal` 确认理解、应用或迁移目标 |
| 学习记录 | `get_diagnosis` 查看 BKT 估计及证据 | `save_learning_note` 保存计划或反思 |
| 核查 | `get_check_summary` 查看核查与复习状态 | `start_check` 启动或接续核查，不判分 |

远程授权未指定范围时默认只读。写入需获授权并传入 `confirmed=true`，客户端应保留人工确认。工具返回的 `space=local` 和 `space=web` 分别对应本机库和问津账号，两者不会自动同步。

### 哪些已经实测

| 验收对象 | 已取得的证据 | 尚未覆盖 |
| --- | --- | --- |
| Codex | 真实 app-server 发起 OAuth，测试程序提交授权表单。发现 8 个工具，创建项目后从 Web API 核对了项目 ID。 | 公网 HTTPS、用户手动完成完整浏览器流程。 |
| WorkBuddy | 5.9.3 已识别技能，本地服务显示 8/8。模拟云端客户端通过注册、换令牌和 4 个只读工具发现测试。 | 真实云端回调、远程写入和在线模型对话。 |
| 跨端接续 | Codex 建项目，独立 MCP 客户端按 WorkBuddy 配置保存反思，再由 Codex 读回。 | 两个真实客户端通过公网接续同一项目。 |
| 权限与数据 | 验证两名学生隔离、只读拒写、版本冲突、重复写入、授权码防重用、刷新与撤销。 | 部署后的代理配置、重启恢复和并发压力。 |

### 回归记录

上轮选定的回归集共 253 项通过，包含 MCP、Skill、V25 学习逻辑、接口契约和打包检查。该数字涵盖多个模块。本次整理核对了代码与既有记录，未重新执行整套测试。验证期间未调用付费模型，实际使用宿主对话可能消耗用户额度。

## 03  下一步与验收标准

下一项最有价值的验证是让同一名学生在 Codex 建项目、在 WorkBuddy 保存反思，再回到 Codex 读取。建议先把这条路径做成可重复的本地演示，待服务器就绪后按原步骤做公网验收。

### A　没有服务器也能推进

| 优先级 | 工作 | 完成标准 |
| --- | --- | --- |
| 优先 | 整理可复现的交付版本 | 复核并保存 V26 源码、依赖清单和构建脚本。全新目录能重建三个包并启动隔离测试。 |
| 优先 | 完善本地演示与部署模板 | 用临时学生账号和模拟模型跑通项目、反思与核查。补齐网关的容器配置、健康检查、备份和回滚演练。 |
| 开放前 | 完善授权和运维能力 | 设计受保护的授权存储与用户自助撤销，测试重启、过期、越权和限流。日志不记录令牌、授权码或学习正文。 |

当前网关仅支持单进程，授权保存在内存中。访问令牌最长 15 分钟，整次授权最长 8 小时。网关重启后需要重新注册和登录，已保存的学习项目保留。退出网页不保证立即撤销客户端授权。

### B　服务器就绪后开展公网试用

1. 准备独立测试站点与临时账号。可先评估公网 IP 证书，验证证书信任、自动续期、客户端回调及平台对 IP 地址的接受情况。需要时改用域名。
2. 通过同一 HTTPS 入口提供问津登录页和 `/mcp`。检查未授权请求返回 401、服务发现地址正确、内部端口未直接暴露。
3. 在真实 Codex 与 WorkBuddy 上分别验证只读和读写授权。核对两端相同的项目 ID、最新反思与复习状态，再用第二个学生账号验证数据隔离。
4. 撤销其中一个连接，确认旧令牌失效且另一连接仍可使用。记录客户端版本、测试结果和失败原因，对外试用前演练恢复。

### C　通过公网验收后再准备上架

分别核对平台当时的发布规则，准备轻量安装包、权限清单、隐私与数据删除说明、支持渠道及卸载流程。最终用未安装过问津的普通账号验证能否搜索、安装、授权并完成第一次学习。

## 04  开发交接索引

开发分支为 `V26-20261224-Wenjin-Plugin`，基线为 `10ba508ab`。整理时 MCP 新增文件仍在本地工作区，尚未形成独立提交。仅检出基线无法复现本报告中的功能。

| 需要查找的内容 | 仓库位置 |
| --- | --- |
| 技能安装与打包 | [双平台说明](README.md) · [Codex 本地插件源](codex/README.md) · [构建脚本](build_skills.py) |
| 本地服务与学习工具 | [stdio 配置](MCP.md) · [服务入口](../wenjin/mcp_server.py) · [8 个操作](../wenjin/learning/companion.py) |
| 远程服务与账号权限 | [部署指南](MCP-HTTP.md) · [HTTP 网关](../wenjin/mcp_http.py) · [OAuth](../wenjin/mcp_oauth.py) · [Nginx 片段](../deploy/wenjin/mcp-locations.conf) |
| 验收代码 | [技能打包](test_skills.py) · [本地和账号隔离](../tests/multi_user/test_companion_mcp.py) · [远程授权](../tests/multi_user/test_mcp_http.py) |

在已安装依赖的仓库根目录执行以下命令，可复测直接相关的测试子集。要包含真实 Codex 集成测试，需将环境变量 `WENJIN_TEST_CODEX` 指向本机 Codex 原生可执行文件。未设置时该项会跳过。

```powershell
.venv/Scripts/python.exe -m pytest -q integrations/test_skills.py tests/multi_user/test_companion_mcp.py tests/multi_user/test_mcp_http.py
```
