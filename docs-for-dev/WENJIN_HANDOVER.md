# 桂子问津 V23 开发交接手册

[最新开发文档与阶段索引](README.md) · [本阶段专题与验收](08-章节审校与诊断验收/README.md)

交接日期为 2026-12-20（北京时间）。**以用户优化后的本地工作区为开发基准，包含未提交的改动。** GitHub 提交号用于版本对照。线上版本需要单独确认。

**先看这里。** 唯一开发目录是 `C:\Users\21709\Desktop\DeepTutor\DeepTutor`。分支为 `V23-20261118-Deploy`，远端与本地已提交版本均为 `53cab504a`。本机还有 **32 个已修改文件和 8 个未跟踪文件**，其中包括章节审校、个人训练和策略评估的更新。仅克隆 GitHub 会缺少这批工作。接手第一件事是核对[工作区清单](#changes)，保住本地变更和运行数据。

| 接手人想做什么 | 先看哪里 |
| --- | --- |
| 确认版本或切换电脑 | [1 版本](#version) · [8 数据](#data) · [9 备份和部署](#deploy) · [10 本机改动](#changes) |
| 第一次演示给学生 | [2 产品决策](#product) · [3 启动](#local) · [4 学生路径](#walkthrough) |
| 修改前端或智能体 | [5 代码地图](#map) · [6 教学流程](#learning) · [7 诊断和 RSI](#diagnosis) |
| 准备发布或汇报 | [11 已验收范围](#evidence) · [12 回归和排错](#test) · [13 后续安排](#next) · [14 资料索引](#references) |

<a id="version"></a>
## 1. 工作目录与版本

| 项目 | 核对结果 |
| --- | --- |
| 项目与技术名称 | 对学生显示「桂子问津」，陪学角色叫「津津」。源码包、配置前缀和部分基座文档沿用 DeepTutor，业务文档及脚本多用 Wenjin |
| 代码仓库 | [Tangfgjk/EduAgent](https://github.com/Tangfgjk/EduAgent)，origin 为 `https://github.com/Tangfgjk/EduAgent.git` |
| 当前分支 | [V23-20261118-Deploy](https://github.com/Tangfgjk/EduAgent/tree/V23-20261118-Deploy)，跟踪 `origin/V23-20261118-Deploy` |
| 已提交基线 | [53cab504a2e21655280b1aa67dbc43d655af4f13](https://github.com/Tangfgjk/EduAgent/commit/53cab504a2e21655280b1aa67dbc43d655af4f13)，2026-12-19 个性化数学练习与项目历史加载提速。已用 `git ls-remote` 核对 |
| 交接前状态 | 暂存区为空。已跟踪文件的差异为 1,360 行新增、351 行删除，未包含未跟踪文件，也未包含本次交接文档 |
| 运行位置 | 本机 Windows + Docker Desktop，应用进程运行在 Windows，业务 PostgreSQL 在 Docker。分支名含 Deploy 不代表已发布到服务器 |

从任意 PowerShell 先切到下方目录，特别注意桌面上同名的外层目录。以后的命令默认在仓库根目录执行。

```powershell
Set-Location -LiteralPath 'C:\Users\21709\Desktop\DeepTutor\DeepTutor'
git rev-parse --show-toplevel
git status -sb -uall
git branch -vv
git rev-parse HEAD
git rev-parse '@{upstream}'
git ls-remote origin refs/heads/V23-20261118-Deploy
git diff --stat
git diff --cached --stat
```

- 先看本机差异再决定如何同步。不要用强制切分支、清空工作区、重置或直接覆盖目录来解决版本不一致。仅保存 `git diff` 会漏掉新文件。
- 桌面旧版「桂子问津」及其中的 EduAgent 已退出开发流程。旧归档独立保留。旧版 OpenMAIC 仅提供过设计参考，当前互动课堂由本仓库实现，日常启动无需恢复旧服务。不要对旧路径、归档或其他项目执行清理操作。
- 本地 `docs/` 被 Git 忽略，包含初始架构和历史交接页。交接需要单独保留。开发记录统一放在可提交的 `docs-for-dev/`。基座 README、早期设计、旧服务器记录可能与当前端口、界面和数据结构不一致。

<a id="product"></a>
## 2. 产品目标与接手前置知识

桂子问津服务于学生自主学习。学生可以只输入想学的知识点，也可以上传个人资料。津津协助明确想做到什么，依据表现安排讲解、练习和复查。学生能看到调整理由，可以求助、暂停、质疑判分、撤销计划或停止教学方式试用。最终关心的是学生能否减少帮助后独立完成新题，并在一段时间后用于新情境。

| 已经做出的产品决策 | 对后续开发的约束 |
| --- | --- |
| 以学习项目组织内容 | 不恢复旧内置单元选择和管理员内容审核流程。资料可选。保留真实账号、资源归属与工具权限校验 |
| 学生自主确认目标 | 自述、历史成绩和模型预测只帮助决定从哪里开始。无记录表示未知，允许先听讲，读完一章不会自动确认独立能力 |
| 一份项目大纲贯穿学习 | 章节、津津陪学、课堂、我教 AI、独立核查与探究任务沿用同一目标和知识点。会话有各自消息，项目汇总需要共享的状态 |
| 学生拥有选择权 | 是否配置个人模型、发起训练、请求智能选题、调整计划、接受策略试用分别处理。不能把其中一次操作当成全部授权 |
| 持续诊断与教学决策分开 | 留存可追溯的学习事实。BKT、AKT 只提供估计，智能体在允许范围内提出或执行教学决策，程序负责检查与记录 |
| 多人使用 | 个人训练限定本人当前工作区和项目。保留 BKT，AKT 使用已有权重做个人推理。共享重新训练另行立项 |
| 中文界面、少打扰 | 学习页优先显示下一步，提示和换讲法靠近输入区。详细证据、策略、模型统计放在项目诊断和支持页 |

**几个容易混淆的词**

- 账号决定谁在使用。工作区决定可见的资源范围。项目在代码中常叫 topic 或 mastery path，标识为 `path_id`。项目下的知识点常叫 objective 或 KP，标识为 `kp_id`。
- 会话 `session_id` 是一条对话。一个 turn 是一次交互执行。学习事实要能回到原题、作答、帮助、评分、目标和来源版本。项目进度与单条对话的滚动位置分开处理。
- 个人大模型指学生配置的外部提供方。个人训练指本地拟合 BKT 参数。RSI 在这里指根据可比的学习表现改进个人教学策略。三者的触发方式、权限和效果指标都不同。

<a id="local"></a>
## 3. 本机运行与新环境准备

### 3.1 先检查，已在运行时直接打开

[打开本机学习首页](http://127.0.0.1:3782/learning?dt_workspace=) · [检查后端状态](http://127.0.0.1:8001/api/auth/status)。空的 `dt_workspace=` 表示默认工作区。换账号或工作区后不要沿用别人的项目深链。

```powershell
docker compose -f compose.wenjin-postgres.yaml ps
Get-NetTCPConnection -State Listen -LocalPort 3782,8001,55434 -ErrorAction SilentlyContinue |
    Select-Object LocalAddress,LocalPort,OwningProcess
curl.exe -sS -L --max-time 15 --noproxy '*' -o NUL -w '%{http_code}' 'http://127.0.0.1:3782/learning?dt_workspace='
curl.exe -sS --max-time 15 --noproxy '*' -o NUL -w '%{http_code}' http://127.0.0.1:8001/api/auth/status
```

本次复核时 PostgreSQL 为 healthy，前端首次请求返回 307，后端状态接口返回 200。重定向需要看最终页面，状态码不能替代登录和实际作答验收。受限终端可能读不到 Docker 管道或访问不到本机端口。

### 3.2 在已有配置的机器上冷启动

Docker Desktop 使用 Linux 容器。先核对第 8 节的配置文件与原数据卷。确认没有在执行的学习、训练或媒体任务，且端口没有其他项目占用，再按顺序执行需要的步骤。

```powershell
docker compose -f compose.wenjin-postgres.yaml up -d postgres
docker compose -f compose.wenjin-postgres.yaml ps
```

等到数据库 healthy 后执行后端步骤。脚本会检查 8001 的监听进程，若命中相同的 uvicorn 命令会强制重启，执行前还要确认进程属于这个仓库。

```powershell
New-Item -ItemType Directory -Force -Path data/user/runtime | Out-Null
& .\scripts\restart_backend_local.ps1
```

确认后端状态接口可访问，再启动前端。已有 3782 监听时，脚本会拒绝启动。仅在确认进程归属、没有在用的会话且确需替换时停旧前端。改过前端代码应重新构建。

```powershell
& .\scripts\start_web_local.ps1 -Build
```

- 未改前端且已有本机构建，可以省略 `-Build`。脚本固定指向后端 `127.0.0.1:8001`，使用 `web/.next-wenjin-local/standalone/server.js`。需要并行预览可指定空闲 `-Port`，注意构建目录仍可能共享。
- 查 `data/user/runtime/` 下的 `backend-local.log`、`backend-local-error.log`、`web-3782.log`、`web-3782-error.log`。先看进程与错误日志，再考虑清理构建产物。不要把模型密钥、对话、Cookie 或学生信息复制到工单。

### 3.3 换机器或新建隔离环境

本机实测 Python 3.13.5、Node.js 22.17.1、npm 10.9.2。前端采用 Next.js 和 React，后端采用 FastAPI、Python 服务和 WebSocket。依赖以 `pyproject.toml`、`requirements/`、`web/package.json` 与锁文件为准。Windows 建议使用短路径，并检查长路径支持。新环境在干净的目标目录安装，不覆盖仍在运行的虚拟环境。

```powershell
py -3.13 -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements/full.txt
.venv/Scripts/python.exe -m pip install -e . --no-deps
Push-Location web
try {
    npm.cmd ci
} finally {
    Pop-Location
}
```

安装本身不包含数据库、账号、题库、权重、个人模型配置、语音模型和媒体文件。需要历史数据时按[数据清单](#data)与[恢复流程](#deploy)单独交接。仅做开发时优先使用隔离的合成数据。不要把 Windows 的虚拟环境、node_modules 或本机构建直接搬到 Linux。

<a id="walkthrough"></a>
## 4. 跟着学生走一遍

建议用隔离测试账号和一个简单主题走查。例如「我想独立用二元一次方程组解决实际问题」。下表包含会写入数据和可能调用外部模型的步骤，真实学生账号由本人操作。走查时不用提前制造高分或启用策略。

| 顺序 | 从哪里进入、做什么 | 应看到什么 |
| --- | --- | --- |
| 1 | 注册或登录，通过左下角账号菜单进入「设置 → 我的模型」 | 普通账号按需配置自己的提供方、模型和密钥。试点账号首次按提示改密。核对当前用户和工作区 |
| 2 | 「学习 → 全部项目」，已绑定者展开「历史数学诊断」 | 可查原卷、逐题得分、实际保存的答案和历史估计。选复查方向仅填入学习目标。未绑定者可直接学习 |
| 3 | 新建项目，输入主题或加资料 | 不要求选择内置单元。与津津讨论大纲、确认学习目标和标准。未确认目标应保持待确认 |
| 4 | 「章节与学习」打开章节 | 有资料时核对正文引文与「查看原文」。无资料时检查是否明确按主题生成。可停止生成，失败后可重试 |
| 5 | 在项目内开始津津陪学，尝试独立回答，再请求一次提示 | 当前知识点、已提供帮助与后续任务可追溯。新建同项目对话检查是否接续，旧会话仍能单独打开 |
| 6 | 进入「互动课堂」选择章节，或「我教 AI」解释概念 | 对应同一大纲。可把课堂当前页的疑问带回陪学。AI 追问和讲解记录与独立核查分开 |
| 7 | 进入「独立核查」或「探究任务与作品」 | 按目标完成新题，或确认任务、保存作品、检查与修订。复查未到期时应显示等待 |
| 8 | 「学习诊断 → 证据溯源」，再看「诊断与推荐练习」 | 能查作答来源、评分与帮助状态。题库选择年级，点击选项即提交，题库作答进入单独记录 |
| 9 | 「个人模型训练 → 训练并更新诊断」，查看「计划变化」 | 数据不足有具体差额。合格时可查看训练结果和规划理由。有实际调整时可撤销，答题记录保留 |
| 10 | 「学习画像与支持 → 长期经历与策略库」，或从诊断打开「RSI 策略效果」 | 看个人轨迹、试用条件和证据缺口。自愿试用，后续用即时与延迟新题验证，允许停止或回退 |

<a id="map"></a>
## 5. 架构与代码地图

基座采用两类扩展。Tool 是模型一次调用的工具，Capability 管理多阶段执行。改页面通常先看组件和接口，改教学行为要追到领域规则、事务、持久化和回放。先读 [AGENTS.md](../AGENTS.md) 与 [架构说明](ARCHITECTURE.md)。

```text
浏览器 Next.js / React
  ├─ HTTP → FastAPI → mastery_path.py → 项目、诊断、课堂、探究等领域服务
  └─ /ws → TurnApplicationService → TurnEngine → ChatOrchestrator
                  └─ 会话持久化与事件回放        └─ Capability / Tools
                   ↓
  账号和工作区上下文 → PostgreSQL 业务记录 + 本地文件和私有配置
  后台任务 → 个人训练、课堂生成、媒体处理、探究检查 → 状态查询与结果校验
```

**代码根路径。** 页面见 `web/app/(workspace)/learning/`。下表组件均在 [web/components/learning](../web/components/learning/)，默认扩展名为 `.tsx`。后端模块均在 [deeptutor/learning](../deeptutor/learning/)，默认扩展名为 `.py`。表中 P 代表 `/learning/projects/{pathId}`，花括号要换成实际标识。括号目录不会出现在浏览器地址中。

| 功能与页面 | 主要组件 | 后端起点 |
| --- | --- | --- |
| 学习首页 `/learning`、项目创建 | UnifiedLearningHome、LearningHistory、NewLearningPage | projects、topic_generation、topic_materials |
| P 项目、对话、章节、资料、练习 | LearningProject、GoalContractPanel、ProjectPractice | service、models、storage、goal_contract、outline_revision |
| P/chapters/{chapterId} | LearningProject、ChapterEvidence | projects、chapter_sources、chapter_review |
| `/learning/mastery/{pathId}/sessions/{sessionId}` | 对应路由页、LearningShell、LearningProcessReview | project_continuity、teaching、policy、wenjin、prompts |
| P/checks | IndependentChecks | check_cycles、assessment、grading、semantic_assessment、lesson_evidence |
| P/classroom | Classroom、ClassroomPlayer、SlideCanvas、LinearSimulation | classroom、teaching_deck、slide_visuals、visual_practice |
| P/classroom/{cid}/edit、媒体 | ClassroomEditor、ClassroomVersions、ClassroomMedia | classroom_editing、classroom_media、classroom_av |
| P/teach-ai | TeachAI | teach_ai |
| P/inquiry | InquiryWorkspace、InquiryContractEditor | inquiry、inquiry_models、inquiry_jobs、inquiry_verification |
| P/diagnosis 综合诊断 | DiagnosisCenter、DiagnosticFactsPanel、DiagnosticImpact、ExternalDiagnosisPanel | diagnosis、diagnosis_models、diagnostic_datasets、diagnostic_impact、external_diagnoses |
| 原卷、推荐练习 | ExamQuestion、MathPractice | math_bank、akt_cpu、math_strategy、math_teaching |
| 个人训练、决策与计划 | PersonalTraining、DiagnosticAgent、PlanVersions | bkt、personal_training、training_jobs、diagnostic_summary、diagnostic_agent、plan_versions |
| P/support 和 P/support#strategy | LearningSupport | learning_support、longitudinal、self_regulation、strategy_library、strategy_effects |

**查接口。** 从 [项目 API 封装](../web/lib/learning-project-api.ts) 和 [路由实现](../deeptutor/api/routers/mastery_path.py) 双向核对。前缀为 `/api/mastery-paths`。下面除首行外，都要再加 `/topics/{path_id}`。查询数据时优先使用 GET，提交、撤销与生成均可能写入记录。

| 用途 | 代表性后缀 |
| --- | --- |
| 全局入口 | `/topics/index`、`/math-history`、`/classroom-media/capabilities` |
| 目标和对话 | `/goal-contract`、`/sessions`、`/map` |
| 查章节进度与引文 | `/chapters/{chapter_id}/status`、`/chapters/{chapter_id}/references/{ref}` |
| 查学习证据与数据集 | `/diagnostic-facts`、`/diagnosis/evidence`、`/diagnosis/source`、`/diagnosis/datasets` |
| 已有诊断导入 | `/diagnostic-imports/preview`、`/diagnostic-imports`、`/diagnostic-impact` |
| 题库和训练 | `/diagnosis/math`、`/diagnosis/math/round`、`/diagnosis/training`、`/diagnosis/training/jobs` |
| 区分两种回退 | `/diagnosis/training/rollback` 回退模型，`/diagnosis/plans/rollback` 撤销计划 |
| 其他活动 | `/classrooms`、`/teach-ai`、`/inquiry`、`/learning-support`、`/strategy-library` |

用 `rg -n 'diagnosis/training|diagnosis/math' deeptutor/api/routers/mastery_path.py web` 查调用链。启动和后台任务生命周期看 [API 入口](../deeptutor/api/main.py)，会话注入章内容看 [会话执行环境](../deeptutor/services/session/_turn_runtime_shared.py)。只改提示词无法替代服务端的权限、计分及版本检查。

<a id="learning"></a>
## 6. 学习过程如何接续

### 6.1 目标、证据与脚手架

1. 先了解学生想解决的问题和已有基础。未知时安排小任务，也允许先听讲。工具 `mastery_goal_propose` 只能给出建议，由学生确认后形成 GoalContract。仅修改可用时间不清空能力记录，改变验收目标后以新版本核查。
2. 理解概念看辨认和解释，独立应用看解释和应用，迁移解决问题看应用和迁移。至少有两项不同的新任务覆盖目标能力。迁移还要满足延迟复习和迁移轮次。最近遇到困难需要重新检查。
3. 选择先试、听讲、提示、换讲法、回顾或暂停。区分学生偏好、系统建议、实际交付和作答时得到的帮助。帮助状态未知不能算独立。撤架依据多次独立新任务、跨会话或跨日表现、目标与延迟核查，逐级调整，学生可以再求助。
4. 同项目新对话应恢复目标、当前知识点、相关进度、可用资料和支持状态。检查 `project_continuity.py` 的交接信息及会话归属。需要逐字回顾请打开原会话。另一个项目的经历须由本人建立关联，只用于参考方法，不复制掌握度、训练参数或达标资格。
5. 评分区分程序确定性核对和模型语义反馈。程序按原任务重新核对，精确核对可标记 `deterministic / native-exact-v2`。语义反馈可帮助解释，学生可以质疑或要求重核。即使答案完全匹配，原题与参考答案仍可能需要复核。

### 6.2 资料检索与章节审校（含本机未提交更新）

- 每项目至多 16 份 TXT、Markdown、PDF 或 DOCX，单份至多 16 MB，取前 12 万个解析字符。长文建议拆分，扫描件先 OCR。移除项目关联不应误删其他项目仍在用的上传。
- 用章名、目标和知识点在当前工作区做中文双字与词项检索。窗口 740 字符、步长 600，首轮最多 24 个片段，补查每轮最多 8 个未用片段。优先覆盖多个来源。没有可读匹配片段时按主题生成，不能伪造引用。
- 撰写与审校由不同角色分别调用当前账号所选模型。正常通过至少两次调用，程序核验引用编号，审校角色复查论点、例题和引文。最多修订两次，单次调用超时 180 秒。引用位置是解析文本字符范围，不能当作 PDF 页码。
- 重新打开页面可跟踪进度。超过 240 秒无进展可重新发起。取消可阻止后续发布，已发出的请求可能计费。审校无效、来源变化、已取消时都不应发布。重启后不能保证从原步骤自动续写。
- 按输入签名复用已发布章。资料、目标、大纲改变后检查失效，最近 100 条失效章仅保留摘要。旧未审校章首次访问会重新生成。历史作答保留原版本，缺失资料版本的旧记录按 0 处理。不能让旧课堂任务使用已失效的来源继续生成。

### 6.3 课堂、表达和探究

**互动课堂。** 沿用项目大纲生成讲解型课件，提供公式、示例、图示、模拟和提问入口。已准备的页面可先学，完整范围及 PDF/PPTX 导出需要课件全部就绪。「配音与视频」可按页、章或整课生成，通过现有幻灯片、讲解高亮、字幕和配音制作视频。支持任务进度、停止、失败后续做、播放位置和倍速接续。具体可用能力取决于部署的语音与媒体依赖。

**编辑与版本。** 草稿可改文字、版式、白板、讲稿和页序。不能直接编辑私有答案契约。发布后生成新课堂 ID，旧版与证据保留。改过的内容标注待核查，媒体与导出需按新版本再生成。旧版资源、学生和其他工作区之间不能串用。

**我教 AI。** 让学生主动解释概念，由 AI 追问理由、边界与反例，学生再修正表达。查看追问获得的帮助，另安排独立新题验证。表达流畅不能自动授予掌握状态。

**探究任务与作品。** 学生确认实际问题、产出标准、约束和里程碑，保存作品及贡献来源。程序检查支持的数值规则，开放标准给带原文依据的建议。可比较、导出和恢复作品。恢复另建版本，修改标准形成新任务契约。作品、反馈和独立作答分别保留。

<a id="diagnosis"></a>
## 7. 诊断、选题、训练、决策与 RSI

### 7.1 先分清学生的几类记录

| 记录 | 如何产生 | 能用于什么 | 不能直接推出什么 |
| --- | --- | --- | --- |
| 原考试与按日快照 | 已授权的试点批量导入，绑定本人账号 | 查历史、找复查起点、本地回放 | 现在的能力、项目达标或本次独立表现 |
| 项目已有诊断 | 项目级预览、导入、查看影响、撤销 | 补充诊断线索，查来源和影响 | 替代当前任务核查或给其他账号绑定试卷 |
| 当前项目学习事实 | 对话任务、核查、求助、修订、作品等带来源事件 | 还原过程、判断下一步、筛选训练样本 | 聊天条数等于有效训练量 |
| 题库作答 | 学生在推荐练习提交选项，服务端验证题目和轮次 | 题库 BKT、AKT 候选预测、后续选题和授权范围内的教学决策 | 自动增加个人项目训练样本、直接撤架或改历史试卷 |
| 个人 BKT 训练 | 学生主动触发，系统从项目证据生成快照 | 比较新旧参数、重算诊断、触发规划判断 | 模型预测有进步就一定提升学习效果 |
| RSI 策略试用 | 实际交付了哪种支持，再关联后续独立新题 | 比较原策略与候选策略、观察保持和迁移 | 仅靠模型建议或一次高分就证明有效 |

例如，学生听完一节课，做对一题推荐练习，再在提示后答对陪学任务。课堂有进度，题库有新预测，陪学记录为受助成功。此时个人 BKT 合格训练量完全可能仍是 0。先在「证据溯源」确认记录种类和排除原因。

### 7.2 AKT 和历史数学状态

- AKT（注意力知识追踪）使用已核验的既有权重，在 CPU 上按个人历史推理。输入包含知识点索引、习题索引、历史作答结果，输出针对目标题的答对概率估计。没有为每位学生重新训练一套深度网络。
- 434 维历史向量从原系统的 `legacy_student_states` 按日期导入。每一维有固定知识点映射。核验函数 `akt_cpu.replay` 将多知识点记录按知识点展开，对同一知识点对应的预测求平均并保留四位小数，用来比对原快照。不要把当前一道新题的预测直接扩成 434 维。
- 当前历史参考使用每个知识点最近一次有效的正值，0 按未测处理。保留来源日期、时距、有效次数与可用时的变化值。原卷得分 0 是另一种字段。未记录答案、答错、未测三种情况分别展示。多个题干共享大题分数时页面只计一次分数，保留原始明细供回放。
- 试点题库与权重为受限运行数据。核对 [初始字段及全部维度](07-数学诊断与推荐练习/WENJIN_INITIAL_STATE_FIELDS_2026-12-14.md) 和 [导入规则](07-数学诊断与推荐练习/WENJIN_MATH_PILOT_2026-12-13.md)。日常核验使用只读脚本，勿重复执行导入、样本替换或撤销批次。

### 7.3 具体怎样选题

1. 默认本地选题。按学习目标、年级、复习需求和前置知识筛选可自动评分的单选题，排除本人已做题干。最近至多三次表现加一个有效历史估计做平滑，缺失用中性值 0.5。有可用主知识点 BKT 时，当前策略使用近期平滑值 70%、BKT 30%。权重待实测校准。
2. 学生主动点击「智能选题」且个人模型和项目授权有效时，给模型最多八个匿名目标选项。模型只能建议目标序号、意图、难度、概率区间、题量和帮助。程序校验建议，越界或不可用时回到本地策略。打开练习页面本身不会调用智能选题。
3. 按知识点与难度召回至多 30 道候选。AKT 每行复用至多 199 个历史交互，最后一个位置放当前候选的知识点和题目索引。候选相互不可见。本地综合知识点覆盖和优先级、难度差、预测与期望区间的距离排序。
4. 每轮最多五题，有效期 24 小时。按用户、工作区、项目、目标、入口、年级和题库版本隔离。选项点击即提交。服务端核对轮次、判分、更新题库状态再排序，保留作答前依据 `math_trials.body.selection` 和 `math.strategy` 事件。
5. 同主知识点最近至多 12 次有策略记录的练习可按意图看反馈。预测未经充分校准，正确率和预测均方误差用于观察。算法入口与限制见 [数学选题](07-数学诊断与推荐练习/WENJIN_MATH_SELECTION_2026-12-14.md)。

### 7.4 项目个人 BKT 与训练任务

BKT（贝叶斯知识追踪）用初始掌握、学习转移、猜对与失误等参数，根据连续作答更新知识状态。日常更新与重新拟合参数是两个动作。学生样本不足时可以继续学习。

| 检查项 | 当前工作区规则 |
| --- | --- |
| 可用样本 | 只看本人当前工作区及项目、来源可追溯且合格的独立二元作答。排除历史试卷、模型预测、题库练习、自述、模拟、受助、未知帮助、作废及待核验的语义评分 |
| 分序列 | 按知识点范围、能力、题型、评分方式和版本分开。单序列至少 10 条，至少两个有效序列，合计至少 50 条。短序列不补总数 |
| 拟合和验证 | 各序列按时间取前 80% 向下取整拟合，后段逐题预测。拟合数据需有两类结果，验证至少 10 条。避免随机打散泄漏未来信息 |
| 启用 | 对相同验证集，Log loss 严格下降且 Brier 不升高。前者对过度自信的错误更敏感，后者是概率预测的均方误差。均越低越好 |
| 并发保护 | 持久化训练任务，按作用域、项目和修订号去重。检查项目、快照编号、版本及内容摘要。计算中项目已变化时保留原参数并跳过过期规划 |
| 结果与回退 | 合格时启用新参数、重算诊断并进入规划判断。核实当前生效指针和历史运行记录，回退后以当前指针展示。回退训练参数、撤销计划、停止策略试用是三个操作 |

查问题从 `diagnostic_datasets.py` 看筛选和快照，再查 `training_jobs.py` 的任务状态、`personal_training.py` 的验证与生效、`bkt.py` 的计算。只读复核时不要点击训练按钮。

### 7.5 智能体决策与数据外发

- 学生个人模型入口在 [PersonalModelsSection](../web/features/settings/sections/models/PersonalModelsSection.tsx)。普通陪学曾为试点配置共享使用权限，不能据此代用管理员、同学或服务器密钥发送个人诊断。个人诊断配置由 `diagnostic_agent.personal_config` 校验本人独立账号、单份有效配置和允许的服务地址。当前识别 openai、deepseek、anthropic、gemini、dashscope、moonshot。
- 已确认的外发范围是**脱敏诊断摘要，仅用于学生个人教学决策，发往其自行配置的提供方**。项目「个性化教学决策」开关、智能选题按钮、作答后自动调整复选框和 RSI 试用各有作用。项目外发开关默认值应查当前项目，关闭只影响后续相关请求，已经发出的请求无法撤回。普通聊天、上传内容生成和课堂调用需按各自功能另审。
- 摘要由 `diagnostic_summary.py` 投影。可包含目标确认状态、层级、阶段、学习偏好、可可靠解析的时间预算、匿名章节和知识点代号、先修依赖、任务计数及训练验证指标。题库可增加年级、入口、覆盖、历史估计及月龄、近期结果、AKT 预测、题库 BKT、难度与候选数量。不得把姓名、学生编号、整段对话、题干、答案、上传原文、完整向量和密钥拼入诊断摘要。
- 服务端检查决策与当前版本，允许保留原计划。训练后无法调用个人模型时保留原计划，训练结果仍可查看。推荐题提交后另有本地决策路径。查看「发送范围与决策记录」及「计划变化」。准备请求的字段名不能证明服务商实际收到数据。撤销保留作答事实，并暂停再次自动调序。

### 7.6 RSI 如何体现

入口为「学习画像与支持 → 长期经历与策略库 → 教学方式试用」。查看观察依据、候选、原策略、试用选择、实际交付、后测、晋升及回退。长期快照区分独立表现、受助表现、模型反馈、作品和学生自述。没有表现时保持未知。

- 只比较本项目当前候选与其原策略。使用相同目标和资料版本，按知识点、题型、能力、目标与评分版本分组。一次作答最多归于一次先前的实际交付。
- 即时后测在交付后 24 小时内。延迟后测在 24 小时至 14 天内，使用应用或迁移新题。排除重复题号或任务指纹、来源不明、受助、作废和非二元记录。语义评分仅作探索，题目换一种说法仍有重复风险。
- **每个阶段、每个可比组、每一方至少 12 条**。按组等权比较候选减原策略的正确率差，晋升还要通过即时和延迟的区间检查。不足时显示缺口。样本足但优势不明确时可能显示 `trial_inconclusive`。
- 继续观察启用后独立表现和保持。版本失配、证据作废、明确退步时检查停止或回退。顺序、难度、重复观察等仍可影响结果。现有证据支持说明系统如何记录和调整策略，尚不足以证明教学效果的因果提升。

<a id="data"></a>
## 8. 账号、持久化和新机数据清单

**当前业务数据以 PostgreSQL 为准。** 代码、数据库、私有运行文件和本地原始设计文档需要分别交接。切换机器时先执行[第 9 节](#deploy)的隔离恢复，不要对现有业务库重跑最初迁移。

| 数据 | 位置与用途 |
| --- | --- |
| 本地数据库 | [compose.wenjin-postgres.yaml](../compose.wenjin-postgres.yaml)，Compose 项目 `wenjin-learning`，服务 `postgres`，容器 `wenjin-learning-postgres-1`，镜像 `postgres:17.11`，宿主 `127.0.0.1:55434` 映射 5432，库 `wenjin`，应用角色 `wenjin_app`，卷 `wenjin-learning_postgres_data` |
| 连接与业务映射 | `data/system/postgres/connection.json` 保存私有连接，`business.json` 记录相对资源路径、稳定 scope 与 schema 映射。另有 `compose.env` 和 `init.sql`。不要把值放入 Git、对话或截图 |
| 账号和会话 | `account_records` 是业务账号记录，旧 `account_registry` 冻结。对话、消息、轮次按业务作用域保存。文件名 `sqlite_store.py` 不足以判定实际后端 |
| 学习项目 | `mastery_paths.state_json` 与 revision、`mastery_path_sessions`、`mastery_topic_sources`、`mastery_events`、`mastery_learning_evidence` 分别承载状态、关联、资料、事件与证据。不要绕开事务手改 JSON |
| 个人诊断 | `diagnostic_datasets` 为证据快照，`personal_training_jobs` 为持久任务，`personal_training_runs` 为运行历史，`personal_active_models` 指向生效和可回退版本 |
| 数学试点 | `math_catalog` 题库与映射，`math_profiles` 的 body.history 和 body.snapshots，`math_papers` 原卷，`math_trials` 新题作答。试点归档另存 |
| 课堂与探究 | `wenjin_classrooms`、`wenjin_classroom_drafts`、`wenjin_classroom_assets`、`wenjin_inquiry_jobs`。媒体文件另见 `data/system/classroom-assets/` |
| 账号私有文件 | 管理员工作区常见于 `data/user/`，普通账号位于 `data/users/<uid>/`，服务端私有目录包括 `data/system/user-secrets/`。项目上传解析文本位于工作区下的 `learning/project_uploads/<source_id>/parsed.json` |
| 运行模型 | `data/system/akt/<digest>.pt` 加载前核对哈希。可选离线语音资源位于 `data/system/voice/models/`。保留模型版本、来源和许可证 |

**读写边界。** 从 [运行根目录解析](../deeptutor/runtime/home.py)、[账号路径](../deeptutor/multi_user/paths.py)、[工作区上下文](../deeptutor/services/workspace/context.py)、[PostgreSQL 适配](../deeptutor/services/storage/postgres_adapter.py) 和 [账号存储](../deeptutor/services/storage/postgres_accounts.py) 开始。进程必须解析到预期的运行根目录。检查 `DEEPTUTOR_HOME` 和启动工作目录。按资源映射查业务 schema，对共享表还要校验 owner、scope、project 等字段。新账号首次初始化后检查登记和隔离。项目名、会话 URL 及前端传入的标识都不能代替权限验证。

**只核对文件是否存在，不打印配置内容。**

```powershell
Get-Location
Get-Item Env:DEEPTUTOR_HOME -ErrorAction SilentlyContinue
foreach ($file in 'business.json','connection.json','compose.env','init.sql') {
    [PSCustomObject]@{ File = $file; Present = Test-Path -LiteralPath (Join-Path 'data/system/postgres' $file) }
}
docker volume inspect wenjin-learning_postgres_data --format '{{.Name}}'
```

历史迁移基线为 4 个业务库、53 张表、49,176 条记录，仅代表迁移时点。详见 [业务切换验收](02-项目与个人训练/WENJIN_1_5_ACCEPTANCE_2026-11-12.md)。旧 SQLite、users.json 和暂存迁移脚本不能覆盖现在的业务库。缺少映射或突然出现空数据时，先停写查运行根目录、登录账号、工作区、端口和数据卷。

<a id="deploy"></a>
## 9. 备份、恢复与部署

### 9.1 转移前

1. 保存当前代码及第 10 节列出的全部差异。另保留本机 `docs/` 与已有独立归档。确认受限资料的接收人有权限。禁止把真实学生名单、口令、会话、题卷、权重、数据库和运行目录放入 Git。
2. 非代码依赖按需安装。个人拟合见 `requirements/diagnosis-training.txt`，数据库见 `requirements/postgres.txt`，CPU AKT 见 `requirements/akt-cpu.txt`，媒体见 `requirements/classroom-media.txt`，语音见 `requirements/local-voice.txt`。离线参考验证依赖不等于运行依赖。
3. 计划停写窗口，停止应用和后台写入，关闭其他数据库客户端，保持 PostgreSQL 运行。先备到仓库外全新、访问受控、有足够空间的私有目录。单库备份脚本 `scripts/backup_wenjin_postgres.py` 不含媒体和私有文件。完整交接用 [配套备份脚本](../scripts/backup_wenjin_release.py)。

下方是维护窗口命令模板。本次文档交接没有执行备份、恢复或重启。请先将环境变量设为受控目录的绝对路径，备份目标必须尚不存在。

```powershell
if (-not $env:WENJIN_BACKUP_TARGET) { throw 'Set a new private backup directory first' }
.venv/Scripts/python.exe scripts/backup_wenjin_release.py --directory "$env:WENJIN_BACKUP_TARGET"
```

检查 `manifest.json`、`database.dump`、`runtime.tar.gz` 和摘要。清单记录 Git 提交号，**不保存本机代码差异**。包内含敏感信息，按未加密数据保护并单独加密传输。排除项包括 `data/backups/`、`data/private/deployment/`、`data/system/postgres/compose.env` 与 `init.sql`。数据库角色和初始化配置需安全另备或在目标环境重建。

### 9.2 在隔离环境恢复

1. 准备单独实例、空库、角色、数据卷、目录、端口和匹配代码。不能复用当前库名与连接组合做演练。确认 Compose 顶层项目名与卷不会指回原环境。核对包来源和哈希后，按[部署手册](05-部署与离线语音/WENJIN_SERVER_DEPLOYMENT_2026-11-18.md)恢复数据库及同批私有文件。
2. **启动应用前**检查目标 `DEEPTUTOR_HOME`、目标目录下 `connection.json` 和业务映射。对目标库执行 [恢复验证](../scripts/verify_wenjin_release.py)，传入备份清单路径。下列命令仅用于已还原的隔离环境。

```powershell
if (-not $env:DEEPTUTOR_HOME -or -not $env:WENJIN_RESTORE_MANIFEST) { throw 'Check restore paths first' }
.venv/Scripts/python.exe scripts/verify_wenjin_release.py "$env:WENJIN_RESTORE_MANIFEST"
```

3. 验证比较表清单、行数、内容及文件摘要，允许连接文件随目标变化。遇到旧绝对路径，先检查 `scripts/relocate_wenjin_workspaces.py` 和 `scripts/relocate_wenjin_release.py` 的适用条件。先保留原件，迁移后单独复核上传、媒体、工作区与证据引用。
4. 再启动后端和前端。核对老账号、对话、原卷、项目、媒体与诊断。用两个隔离账号检查同名项目不可互读，直接访问对方资源应拒绝。验证重启后任务、模型和计划状态。出现异常先停止新写入，按同一批次的应用、数据库和文件回退，保留切换后新增记录供核对。

### 9.3 服务器与本地语音

- 既有 Linux 部署记录使用 `/opt/guiziwenjin`、Docker、Nginx 和 HTTPS。部署前查 `deploy/wenjin/`、`scripts/check_wenjin_deployment.py` 和对应版本验收文档。确认 WebSocket、登录 Cookie、代理超时、视频 Range、导出、数据库只在内网或回环可达，以及磁盘增长。不要直接套用历史主机信息。
- 离线中文语音可用 sherpa-onnx 与 Vosk，按 `deploy/wenjin/local-voice-models.json` 校验模型并设置 `WENJIN_LOCAL_VOICE_ENABLED=true`。个人明确选择的提供方失败时检查该配置。无声、无视频还要拆开查文本、配音、字幕、画面与编码。
- 11 月有服务器验收记录。本次未连接生产环境，线上版本、试点绑定和当前容量未知。发布后要单独记录实际提交、数据库批次和验收结果。

<a id="changes"></a>
## 10. 交接基线与本机全部改动

**本次基准是用户已经优化的本地代码。** 由 Git 提交 `53cab504a` 和下列 40 份工作区文件共同构成。文件清单及摘要记录于 2026-12-20，记录的是文档归档前的工作区，不含交接手册、入口与后续文档整理。若与历史文档冲突，先对照当前实现与测试。不要用远端覆盖这些更新。

> 归档说明　清单保留原始路径以便还原当时的校验值。两份 12 月 19 日文档目前收录在 [08 · 章节审校与诊断验收](08-章节审校与诊断验收/README.md)。当前 Git 状态还会出现归档引起的文档移动，请另用 `git status -sb -uall` 核实。

| 时间 | 工作里程碑 |
| --- | --- |
| V21 / V22 | 基座中文化与品牌、账号、项目空间、津津陪学和早期诊断。旧版本记录只供追溯 |
| 11 月 V23 | 目标、学习支持、业务库、个人训练、可回退计划、互动课堂、讲解媒体、课件编辑、部署与语音。11 月 24 日 `34df35beb` 记录离线语音与陪学延时验收 |
| 12 月 12 日 `a994eeef0` | 探究任务与作品、个人教学策略库及长期学习经历 |
| 12 月 13 日 `c00195518` | 历史数学试点、个人 AKT 推理、可审计的教学决策。早期汇报引用该提交 |
| 12 月 19 日 `53cab504a` | 个性化数学练习、历史记录加载提速，当前已推送的对照版本 |
| 本机资料与课堂更新 | 新增检索与章节审校、进度、取消、来源预览及版本失效。同步修改 API、资料注入、课堂、原子文件写入、前端和测试 |
| 本机个人训练与策略更新 | 样本筛选、快照有效性、训练任务及回退展示、诊断证据、RSI 分组和后测归属、验收脚本与测试 |

<details>
<summary>展开查看 32 个已修改文件和 8 个未跟踪文件。M 表示已有文件修改，?? 表示本机新增</summary>

```text
 M deeptutor/api/routers/mastery_path.py
 M deeptutor/learning/bkt.py
 M deeptutor/learning/classroom.py
 M deeptutor/learning/diagnosis.py
 M deeptutor/learning/diagnosis_models.py
 M deeptutor/learning/diagnostic_datasets.py
 M deeptutor/learning/diagnostic_summary.py
 M deeptutor/learning/goal_contract.py
 M deeptutor/learning/models.py
 M deeptutor/learning/personal_training.py
 M deeptutor/learning/projects.py
 M deeptutor/learning/service.py
 M deeptutor/learning/storage.py
 M deeptutor/learning/strategy_effects.py
 M deeptutor/learning/strategy_library.py
 M deeptutor/learning/training_jobs.py
 M deeptutor/services/file_io.py
 M deeptutor/services/session/_turn_runtime_shared.py
 M tests/capabilities/test_diagnostic_agent.py
 M tests/capabilities/test_learning_projects.py
 M tests/capabilities/test_learning_support.py
 M tests/capabilities/test_personal_training.py
 M tests/capabilities/test_postgres_training_integration.py
 M web/components/learning/DiagnosisCenter.tsx
 M web/components/learning/DiagnosticFactsPanel.tsx
 M web/components/learning/LearningProject.tsx
 M web/components/learning/LearningSupport.tsx
 M web/components/learning/PersonalTraining.tsx
 M web/components/learning/UnifiedLearningHome.tsx
 M web/lib/learning-project-api.ts
 M web/tests/learning-support.spec.tsx
 M web/tests/personal-training.spec.tsx
?? deeptutor/learning/chapter_review.py
?? deeptutor/learning/chapter_sources.py
?? docs-for-dev/WENJIN_CHAPTER_REVIEW_2026-12-19.md
?? docs-for-dev/WENJIN_DIAGNOSIS_RSI_ACCEPTANCE_2026-12-19.md
?? scripts/check_pilot_diagnosis.py
?? web/components/learning/ChapterEvidence.tsx
?? web/scripts/verify-student-diagnosis.cjs
?? web/tests/chapter-evidence.spec.tsx
```

</details>

<details>
<summary>核实未提交工作区是否仍与交接时相同</summary>

上述 40 份文件按 Git 状态顺序，以每份文件原始字节的 SHA-256、两个空格、相对路径组成一行，行间 LF，最后一行无换行。整体 UTF-8 的 SHA-256 为 `D5ED1C8BAC41D5FA3270BEB288753C1E7C08B064325C0F40E761EAAB23F0F074`。先单独核对 HEAD，以下命令按上方固定清单重新计算，只核对这 40 份文件。归档文件按新位置读取并沿用原路径计算。字节或换行变化会改变结果，清单外的新增文件需单独核对。

```powershell
$rows = Get-Content -LiteralPath 'docs-for-dev/WENJIN_HANDOVER.md' -Encoding UTF8 |
    Where-Object { $_ -match '^( M |\?\? )(deeptutor|docs-for-dev|scripts|tests|web)/' }
if ($rows.Count -ne 40) { throw 'Expected 40 baseline files' }
$lines = foreach ($row in $rows) {
    $path = $row.Substring(3)
    $currentPath = $path -replace '^docs-for-dev/', 'docs-for-dev/08-章节审校与诊断验收/'
    $digest = (Get-FileHash -Algorithm SHA256 -LiteralPath $currentPath -ErrorAction Stop).Hash
    "$digest  $path"
}
$sha = [System.Security.Cryptography.SHA256]::Create()
try {
    $bytes = [Text.Encoding]::UTF8.GetBytes(($lines -join "`n"))
    [BitConverter]::ToString($sha.ComputeHash($bytes)).Replace('-', '')
} finally {
    $sha.Dispose()
}
```

</details>

后续若要提交，先分组审查差异与新文件，连同前端、测试和说明一起保存。注意资料版本也进入诊断和策略评估，拆分提交时逐个验证依赖。不要只提交跟踪文件，也不要整仓无差别加入运行数据。文档归档时需同时保留移动前的删除记录、移动后的文件、阶段索引和最新文档入口，避免只提交删除记录。

<a id="evidence"></a>
## 11. 验收结论与汇报口径

### 11.1 有记录支持的结论

下表来自 [12 月 19 日个人诊断与 RSI 验收](08-章节审校与诊断验收/WENJIN_DIAGNOSIS_RSI_ACCEPTANCE_2026-12-19.md)、[章节审校记录](08-章节审校与诊断验收/WENJIN_CHAPTER_REVIEW_2026-12-19.md) 和[试点记录](07-数学诊断与推荐练习/WENJIN_MATH_PILOT_2026-12-13.md)。测试数字对应当时的代码和环境。若后续又有优化，需要重跑对应范围。

| 验收项 | 当时结果 | 解释边界 |
| --- | --- | --- |
| 试点选样 | 原库有考试记录 1,664 人，符合条件 1,466 人，按五档成绩各取短、长历史各一人。保留原试点 9 人，替换无有效答案的全零样本 1 人 | 当前试点是 10 人。原账号及归档不能再算一个有效试点。不能推及全体学生 |
| 历史数据只读 | 10 人，43 场考试，1,032 条逐题记录，430 条明确选择题答案，40 份 434 维按日快照 | 逐题记录可能只有分数。同日多场考试可能对应同一份快照 |
| 本地推荐 | 统一用七年级二元一次方程组探测，10 人均能返回新题和有效 AKT 预测，当时试点新题提交数为 0 | 验证了读档、推理及选题。未代学生答题 |
| 浏览器 | 既有验收账号在 Edge 登录并检查项目诊断、训练准备度、证据、计划与策略入口 | 试点学生登录未通过，未改密码。真实学生本人操作另约 |
| 隔离训练 | 临时账号与隔离 PostgreSQL 表。62 条有来源的合成记录，排除受助和语义评分各一条。剩余 60 条中 48 条拟合、12 条验证 | 验证任务、去重、参数启用与重算、保持计划、同名项目隔离、回退和记录保留 |
| 规划与策略 | 独立用例覆盖调序、撤销、过期快照、策略不足、不可比、晋升、作废与回退 | 使用模拟响应，不能当作学生真实提供方联调或实际教学提升 |
| 工程回归 | 相关后端 1,200 项通过，前端 14 个文件共 63 项通过，Node 路由 2 项通过，TypeScript 和生产构建通过 | 选定范围，未覆盖全仓所有模块。本次交接复核了本地后端日志末尾和已有报告，没有重新运行整套测试 |
| 章节 | 受控响应验证无上传、长文、补检修订、引用、取消、版本变化、重复生成和隔离 | 真实提供方下的引用准确性、教学质量、时延和费用需要单独量测 |

**本次交接现场核对。** 核实本地路径、工作区清单、远端分支、服务端口、数据库容器健康、代码入口与历史报告。未改学生数据、提交作答、调用学生的大模型、发布或覆盖业务代码。历史测试不能自动替代对当前本机基线的再次验收。

**建议汇报用语。** 桂子问津已把目标确认、资料生成、陪学、课堂、表达、探究、独立核查和个人诊断组织在同一个项目内。既有数学记录可以帮助选择复查起点。系统能记录帮助、追溯证据、验证个人预测模型并保留可撤销的策略变化。已完成试点只读核验与隔离工程验证，下一步由学生亲自操作并开展延迟复查，评估独立解题、保持和迁移。

<a id="test"></a>
## 12. 回归测试与常见问题

### 12.1 建议的最小回归

以下为接手者复测命令，包含写入、构建或临时表操作。先选隔离环境与测试账号，检查 PostgreSQL 指向和测试依赖。每条命令检查退出码，失败先处理，跳过的测试单列原因。命令是核心子集，数量不应与历史广覆盖回归直接比较。

```powershell
git diff --check
.venv/Scripts/python.exe -m pytest -q -rs tests/capabilities/test_learning_projects.py deeptutor/learning/tests/test_topic_materials.py tests/multi_user/test_learning_projects_isolation.py
.venv/Scripts/python.exe -m pytest -q -rs tests/capabilities/test_personal_training.py tests/capabilities/test_postgres_training_integration.py tests/capabilities/test_learning_support.py tests/capabilities/test_diagnostic_agent.py
.venv/Scripts/python.exe -m pytest -q -rs tests/capabilities/test_math_strategy.py tests/capabilities/test_math_pilot.py tests/capabilities/test_math_teaching.py tests/multi_user/test_diagnostic_agent_wire.py
.venv/Scripts/python.exe -m pytest -q -rs tests/capabilities/test_teach_ai.py tests/capabilities/test_inquiry_workspace.py tests/capabilities/test_inquiry_jobs.py
```

```powershell
Push-Location web
try {
    npm.cmd run contracts:check
    npm.cmd run typecheck
    npm.cmd run test:unit -- tests/chapter-evidence.spec.tsx tests/learning-project-state.spec.tsx tests/personal-training.spec.tsx tests/learning-support.spec.tsx tests/diagnosis-center.spec.tsx tests/diagnostic-agent.spec.tsx tests/diagnostic-impact.spec.tsx tests/math-selection.spec.tsx tests/math-teaching.spec.tsx tests/teach-ai.spec.tsx
    node ./node_modules/typescript/bin/tsc -p tsconfig.node-tests.json
    node -r ./scripts/register-node-test-aliases.cjs --test ./dist/node-tests/tests/learning-routes.test.js
    npm.cmd run build
} finally {
    Pop-Location
}
```

- 路由测试用 Node 的测试运行器。Vitest 组件测试通过仍要单独核对路由。改接口时查看契约检查输出，审查生成差异。构建不要覆盖正在服务中的目录。
- 发布前扩大到 `deeptutor/learning/tests`、相关 `tests/capabilities`、`tests/multi_user`、会话打开与工作区迁移用例。按需执行前端 `npm.cmd run check:fast`。数据库集成用例若跳过，不能宣布数据库验证通过。
- 在**已授权且已配置试点数据库、权重**的机器上，只读核验可运行 `.venv/Scripts/python.exe -B -X utf8 -m scripts.check_pilot_diagnosis`。先审查 [脚本](../scripts/check_pilot_diagnosis.py)，不要将输出与真实姓名关联发布。
- [浏览器核验脚本](../web/scripts/verify-student-diagnosis.cjs) 仅用于本机授权验收账号。由安全的标准输入提供 JSON，字段为 username、password，可选 project、history。未绑定账号用 history=false。禁止在命令历史、仓库、工单里写明文密码。只有首页通过不代表项目流程已通过。

### 12.2 常见故障排查顺序

| 现象 | 先查 | 再查 |
| --- | --- | --- |
| 页面打不开、打开后仍是旧布局 | 3782 监听、最终跳转、8001 状态、Docker 健康 | 前端实际启动目录和构建时间、环境变量、代理、Cookie 及工作区。改前端后按第 3 节重建 |
| 历史对话慢或点不开 | 区分项目、会话、练习和阅读记录，记录脱敏路由和加载时长 | 区分列表请求、会话加载、事件回放、WebSocket 和首 token 等待。查 401、404、5xx 与服务端日志，不要靠删除对话修复 |
| 看不到历史数学诊断 | 账号是否绑定有效试点，是否在「学习」首页 | 区分无绑定、未登录、历史数据读取失败与模型配置。不能把普通账号指向其他人的档案 |
| 有聊天但无训练数据 | 查证据类型、来源、帮助、评分方式、是否作废 | 查当前项目、有效序列长度、验证数量。不应降门槛或伪造答案填满样本 |
| 训练后计划不动 | 看参数是否通过质量检查、项目是否变化 | 看个人模型、外发开关、进行中的题目、撤销后的暂停和保留理由。保持原计划可能是正确结果 |
| 资料引用缺失、章节一直准备 | 是否为扫描件、超解析范围、检索未命中，是否还在补查修订 | 查状态接口、来源版本、调用超时和取消。原文范围按解析文本计算 |
| 课堂导出或视频失败 | 页面是否全部就绪，是否切换过课堂版本 | 看媒体能力、任务失败步骤、语音模型、编码依赖、磁盘、资源权限和 Range |
| 切账号后看见别人的数据 | 立即暂停受影响的写入与展示，保留最少的脱敏复现信息 | 查会话身份、工作区映射、作用域过滤、前端缓存键与后台任务上下文。增加双账号隔离回归后再恢复 |
| RSI 没有结论 | 是否同意并实际交付了候选策略 | 查同组两边即时和延迟新题、资料版本、帮助与重复题。不能人为改日期代替真实延迟观察 |

<a id="next"></a>
## 13. 接手后的优先事项

| 优先级 | 工作 | 完成标志 |
| --- | --- | --- |
| P0 | 保护本机代码并完成版本交接 | 核对第 10 节清单。经授权后保存完整变更、检查敏感文件、跑回归和契约检查，再提交推送。用全新检出验证新增模块无遗漏 |
| P0 | 在隔离环境复测最新优化 | 同账号跨对话接续、两账号隔离、资料替换和迟到结果、训练中途变更、模型回退、计划撤销、策略作废均有可重复记录 |
| P1 | 安排学生本人试点 | 由学生自行登录和操作，完成下方验收卡，明确通过、失败和未到期。当前约定为只读及隔离验收在先，学生本人操作另约 |
| P1 | 验证真实模型和教学内容 | 在用户授权范围内联调学生自配提供方。核对脱敏、失效请求、保留和调序。抽查有资料、无资料及扫描资料章节，引文、例题和课堂公式正确性，记录耗时与费用 |
| P1 | 部署前可靠性 | 重做备份恢复演练、并发与慢会话测试。分别测项目列表、打开历史、首个有效响应、章节生成和媒体队列的典型及高分位耗时，形成基线 |
| P2 | 验证是否真正帮助学习 | 统计独立率、提示量、延迟保持、新情境迁移、预测校准和策略可比样本。标明样本量、缺失和混杂。补齐历史题图、OCR 和检索覆盖方面的问题 |

### 学生本人验收卡

- [ ] 学生登录并确认历史属于本人。学生选择个人提供方、外发范围和是否试用策略。未授权的部分按本地路径验收。
- [ ] 选择项目并确认目标，学习一章，完成独立新题和一次按需提示。打开证据，核对原会话、原题、帮助、来源版本与评分。
- [ ] 另做一道题库推荐题，检查题库记录与项目证据分别保存。切换同项目对话后接上当前任务，重新打开旧对话验证可读。
- [ ] 学生自愿发起训练。记录是否启用、保持或调整及原因。样本不足按保留参数验收，不要求刷题。发生调整时由学生决定是否撤销。
- [ ] 至少 24 小时后、14 天内回访，用不同任务核查应用或迁移，确认真实交付与延迟后测归属。没有足够可比数据时记录「观察中」。
- [ ] 留存日期、代码版本、脱敏场景、预期、实际、耗时与后续责任项。不要附学生原文、姓名、密码、密钥、完整向量或未经处理的截图。

<a id="references"></a>
## 14. 延伸资料和下一次交接

| 要研究的内容 | 建议阅读顺序 |
| --- | --- |
| 基座和工程约定 | [仓库说明](../AGENTS.md) · [开发](DEVELOPMENT.md) · [测试](TESTING.md) · [架构](ARCHITECTURE.md) |
| 项目历史 | [V23 阶段汇报](07-数学诊断与推荐练习/WENJIN_V23_PROGRESS_2026-12-13.md) · [架构审查](04-学习目标与工程审查/WENJIN_ARCHITECTURE_AUDIT_2026-11-22.md) · [项目工作区](02-项目与个人训练/WENJIN_PROJECT_WORKSPACE_2026-11-11.md) |
| 学习与接续 | [目标标准](04-学习目标与工程审查/WENJIN_GOAL_CONTRACT_2026-11-22.md) · [学习支持](04-学习目标与工程审查/WENJIN_LEARNING_SUPPORT_2026-11-21.md) · [可信学习证据](06-探究任务与长期策略/WENJIN_STEP1_TRUSTED_LEARNING_2026-12-06.md) · [探究作品](06-探究任务与长期策略/WENJIN_STEP2_INQUIRY.md) · [长期经历与策略库](06-探究任务与长期策略/WENJIN_STEP3_LONGITUDINAL_RSI_2026-12-07.md) |
| 章节和课堂 | [章节检索审校](08-章节审校与诊断验收/WENJIN_CHAPTER_REVIEW_2026-12-19.md) · [课件生成](03-互动课堂与课件/WENJIN_CURRICULUM_PPT_IMPLEMENTATION_2026-11-15.md) · [配音与视频](03-互动课堂与课件/WENJIN_CLASSROOM_AV_COMPLETION_2026-11-15.md) · [课件编辑](03-互动课堂与课件/WENJIN_CLASSROOM_EDITING_2026-11-21.md) |
| 诊断和决策 | [BKT](01-诊断基础/WENJIN_BKT_IMPLEMENTATION_2026-11-10.md) · [个人模型](02-项目与个人训练/WENJIN_PERSONAL_MODELS_2026-11-14.md) · [数学试点](07-数学诊断与推荐练习/WENJIN_MATH_PILOT_2026-12-13.md) · [教学决策](07-数学诊断与推荐练习/WENJIN_MATH_PHASE4_2026-12-13.md) · [数学选题](07-数学诊断与推荐练习/WENJIN_MATH_SELECTION_2026-12-14.md) · [诊断与 RSI 验收](08-章节审校与诊断验收/WENJIN_DIAGNOSIS_RSI_ACCEPTANCE_2026-12-19.md) |
| 运行维护 | [迁移与验收](02-项目与个人训练/WENJIN_1_5_ACCEPTANCE_2026-11-12.md) · [部署流程](05-部署与离线语音/WENJIN_SERVER_DEPLOYMENT_2026-11-18.md) · [部署实测](05-部署与离线语音/WENJIN_DEPLOYMENT_ACCEPTANCE_2026-11-24.md) · [离线语音](05-部署与离线语音/WENJIN_LOCAL_VOICE_2026-11-24.md) |

本机原始设计保存在 `docs/`。01 讲总体架构，02–04 讲状态、教学动作与进化接口，05–06 是 UML 和数据字典，07、11 是界面方案，08–10 是融合、对标和早期实施规划。旧 `HANDOVER.md` 与 V1 目标只用于了解设计背景。新增工作以当前实现、用户最新决定与可重复验收为准。部分链接指向本机新增文件，交付仓库时要连同第 10 节的新文件一起提交。

**可以直接交给下一位开发者的开场说明**

> 在 `C:\Users\21709\Desktop\DeepTutor\DeepTutor` 继续开发桂子问津。先读 `docs-for-dev/WENJIN_HANDOVER.md`，核对分支、工作区改动、服务与数据目录。以用户现有本地优化为基准，保留未提交改动。优先完成隔离回归和学生本人验收准备。保持无资料也能学习、按账号隔离、个人训练不跨人、诊断摘要按授权使用、教学调整可解释可撤销。不要用真实学生账号代答，不操作旧版目录或独立归档。

下一次交接请更新日期、分支与提交、本机差异、部署版本、最近一次真实运行结果、跳过原因和下一步。若基线已经提交，改用新提交号并归档第 10 节的旧清单。
