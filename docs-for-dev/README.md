# 桂子问津开发文档

**[打开最新交接手册](WENJIN_HANDOVER.md)**　·　[本机启动](WENJIN_HANDOVER.md#local)　·　[代码地图](WENJIN_HANDOVER.md#map)　·　[验收范围](WENJIN_HANDOVER.md#evidence)　·　[下一步](WENJIN_HANDOVER.md#next)

最近整理于 2026-12-20。当前开发基准为 `V23-20261118-Deploy` 分支及用户本机优化。交接时的远端提交为 `53cab504a`，接手前请[核对本机差异](WENJIN_HANDOVER.md#changes)。

## 最新进展

| 更新 | 直接打开 | 重点 |
| --- | --- | --- |
| 12 月 21 日 | [项目内圆桌研讨（V24）](09-圆桌研讨/WENJIN_ROUNDTABLE_2026-12-21.md) | 封闭立场池、步进互辩与令牌插话、独立审校结论卡、证据隔离 |
| 12 月 20 日 | [项目交接与后续安排](WENJIN_HANDOVER.md) | 环境、使用流程、代码、数据和待办 |
| 12 月 19 日 | [个人训练与 RSI 验收](08-章节审校与诊断验收/WENJIN_DIAGNOSIS_RSI_ACCEPTANCE_2026-12-19.md) | 训练门槛、回退、策略对照和学生验收步骤 |
| 12 月 19 日 | [资料检索与章节审校](08-章节审校与诊断验收/WENJIN_CHAPTER_REVIEW_2026-12-19.md) | 引用溯源、资料版本、取消与重新生成 |
| 12 月 14 日 | [数学选题](07-数学诊断与推荐练习/WENJIN_MATH_SELECTION_2026-12-14.md) · [初始状态字段](07-数学诊断与推荐练习/WENJIN_INITIAL_STATE_FIELDS_2026-12-14.md) | AKT 推理、选题依据和 434 维映射 |

**当前待验收**　试点数据已做只读核验，训练与回退已在隔离环境验证。学生本人操作、真实提供方联调和延迟复查仍需另行安排。汇报可直接参考[验收结论](WENJIN_HANDOVER.md#evidence)。

## 按开发阶段查阅

按开发内容分组，最新阶段在前。部署、课堂等工作有时间重叠。每个目录中的 README 列出方案、实现和验收记录。

| 阶段 | 2026 年 | 查阅重点 |
| --- | --- | --- |
| [09 · 圆桌研讨](09-圆桌研讨/README.md) | 12 月 21 日 | 在学习项目内新增封闭立场池圆桌研讨、步进 Worker、SSE 推送、独立审校结论卡与证据隔离。 |
| [08 · 章节审校与诊断验收](08-章节审校与诊断验收/README.md) | 12 月 19 日 | 改进资料检索、章节审校、诊断训练和教学策略效果评估。 |
| [07 · 数学诊断与推荐练习](07-数学诊断与推荐练习/README.md) | 12 月 13–14 日 | 引入试点历史试卷和 AKT 个人推理，结合近期表现选题，并限制模型可使用的信息。 |
| [06 · 探究任务与长期策略](06-探究任务与长期策略/README.md) | 12 月 6–7 日 | 把可信证据、任务作品与个人策略库串起来，保留学习过程和长期变化。 |
| [05 · 部署与离线语音](05-部署与离线语音/README.md) | 11 月 18–24 日 | 整理服务器部署、数据迁移、HTTPS、离线中文语音和响应速度验收。 |
| [04 · 学习目标与工程审查](04-学习目标与工程审查/README.md) | 11 月 21–23 日 | 明确学习目标、达标标准和逐步减少提示的条件，按架构审查结果修复已有功能。 |
| [03 · 互动课堂与课件](03-互动课堂与课件/README.md) | 11 月 14–21 日 | 共用项目学习目录，生成、编辑、导出和播放课堂课件。 |
| [02 · 项目与个人训练](02-项目与个人训练/README.md) | 11 月 11–14 日 | 用项目接续不同会话，将业务读写切换到 PostgreSQL，支持学生自配模型与个人训练。 |
| [01 · 诊断基础](01-诊断基础/README.md) | 11 月 8–10 日 | 从学习记录中提取可追溯的事实，引入 BKT 和诊断中心。 |

## 如何更新

- 新记录放入对应阶段，文件名沿用 `WENJIN_主题_YYYY-MM-DD.md`。新阶段使用下一个序号建目录，并在目录内建立 README。
- 同步更新阶段清单与本页「最新进展」。结论变化时在旧文档或阶段说明中指出后续记录，保留当时的验收范围。
- 当前开发基准、运行方式或待办变化时，更新固定入口 [WENJIN_HANDOVER.md](WENJIN_HANDOVER.md)。交付前在仓库根目录执行 `.venv/Scripts/python.exe -m pytest -q tests/cli/test_docs_contract.py` 检查链接和索引。

---

## DeepTutor developer and agent handbook

Start here to install, diagnose, or change DeepTutor. This handbook describes
the **1.7.0 source tree**; use the documentation from the same tag when working
on another release. The version authority is
[`deeptutor/__version__.py`](../deeptutor/__version__.py). Commands below run
from the repository root unless a page says otherwise.

## Choose a reading path

| Your task | Read in order | Completion evidence |
| --- | --- | --- |
| Install and configure the app | [Agent setup](AGENT_SETUP.md) → [Storage](DATA_STORAGE.md) | Dependencies, module readiness, actual model response, reachable app |
| Fix an existing installation | [Setup troubleshooting](AGENT_SETUP.md#6-troubleshooting) → the relevant topic below | Original failing action works in the same instance and workspace |
| Develop a change | [Development](DEVELOPMENT.md) → [Architecture](ARCHITECTURE.md) → [Testing](TESTING.md) | Focused regression and applicable project checks |
| Add or complete a UI language | [Languages](I18N.md) → [Testing](TESTING.md) | Catalog parity, typecheck, locale and surface tests |
| Add a tool or capability | [Tool and capability contracts](TOOLS_AND_CAPABILITIES.md) → [Modules](MODULES.md) | Registration, availability, execution and terminal-result tests |
| Build a third-party extension | [Plugins](PLUGINS.md) → [Runnable Learning Echo example](examples/learning_echo/README.md) | Wheel, manifest, approval, worker and frontend checks |
| Investigate streaming or memory | [Events and progress](EVENTS_AND_PROGRESS.md) → [Runtime design](RUNTIME_DESIGN.md) | Persistence/replay and cancellation evidence |
| Deploy or upgrade | [Modules](MODULES.md) → [Containers](CONTAINERIZATION.md) → [Storage](DATA_STORAGE.md) | Matching versions, retained data, readiness and a representative turn |

For a terminal-capable agent, read this index, [AGENTS.md](../AGENTS.md), and
the task's guide before editing. [SKILL.md](../SKILL.md) is the compact CLI
reference. Inspect the checkout, working-tree changes, Python environment and
runtime home before following an example. Keep existing user data and
credentials separate from disposable test fixtures. Diagnose a failing
installation before deciding to reinstall it.

## Topic map

### Runtime and extension development

- [Architecture and source owners](ARCHITECTURE.md): entry points, durable
  turns, frontend boundaries and configuration.
- [Tools and capabilities](TOOLS_AND_CAPABILITIES.md): single-shot tools,
  turn-owning pipelines, context gates and result envelopes.
- [Modules](MODULES.md): distribution ownership, installation and lifecycle.
- [Plugins](PLUGINS.md): manifests, review, workers, HTTP and static pages.
- [Reading extensions](READING_EXTENSIONS.md): verified selection context and
  bounded results.
- [Events and progress](EVENTS_AND_PROGRESS.md): turn replay versus indexing
  progress and process-local notifications.
- [Runtime design](RUNTIME_DESIGN.md): lazy loading, isolated parsing, private
  model history and prompt-cache observability.
- [Claude model synchronization](CLAUDE_MODEL_SYNC.md): SDK discovery, model
  catalogs and isolated provider sessions.
- [Languages](I18N.md): interface versus reply languages, catalog rules and
  every seam a new locale must pass through.
- [Remote Hermes backend](remote-hermes-backend.md): gateway protocol and
  Connected Agents integration.

### Storage, deployment and feature contracts

- [Data storage](DATA_STORAGE.md) and [workspaces](workspaces.md): runtime
  home, account/workspace scope, backups, resource assignment and migration.
- [Server workspace picker](SERVER_WORKSPACE_PICKER.md): browsing allowed
  server folders and selecting a workspace root.
- [Containerization](CONTAINERIZATION.md) and [request screening](SECURITY_GUARD.md):
  deployment configuration, OAuth callback ports and proxy boundaries.
- [Knowledge migration](KNOWLEDGE_MIGRATION.md), [indexing recovery](INDEXING_RECOVERY.md),
  and [source visuals](SOURCE_VISUALS.md): ingestion, publication, original
  evidence and visual assessment.
- [Scientific research](SCIENTIFIC_RESEARCH.md): paper tools, evidence and MCP
  authorization.
- [Practice](PRACTICE.md): question imports, review records and scheduling.
- [Video learning](watching-workspace.md) and [voice](VOICE_CONFIGURATION.md):
  Reading media migration, captions, speech adapters and verification.
- [Answer-quality diagnosis](REASONING_SAFETY_CHECKLIST.md): reproducible
  retrieval, citation, context and assessment failures.

## Keeping this handbook useful

Keep one canonical page for each contract and link to it. Each topic should
point to its implementation owners or regression tests. Update affected
examples when commands, routes, ownership or storage change; generated schemas
and module manifests take precedence over prose. Record what a check proves,
including provider/network or platform limits.

Keep task plans, one-off test counts, screenshots, private paths, downloaded
reference repositories and unrelated product research out of this handbook.
Use PRs or local ignored output for execution evidence. A design proposal is
not current behavior until its implementation can be located and verified.
