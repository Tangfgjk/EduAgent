# Proposal

## Why

桂子问津（Wenjin）当前已在学习项目内落地了津津陪学、章节审校、互动课堂、我教 AI、探究任务和独立核查，但仍缺少最初规划中的「圆桌研讨（A6 / 派生⑤）」高阶认知活动。学生在面对概念辨析、条件边界和开放/两难问题时，需要在一个与当前项目目标和资料打通的多视角辩论场景中观察立场交锋、随时插话追问，并在独立审校下识别共识与分歧，而不是被动接受单一标准答案。

## What Changes

- 新增项目内「圆桌研讨」学习活动：锚定当前学习项目的知识点（`objective_id`），可选关联探究任务作品版本（`inquiry_id` + `artifact_version`）与学生自拟争议问题（留空则由津津自动提炼开场议题）。
- 引入封闭立场席位池与主持机制：由「津津」固定担任主持/收束席，辩论席从服务端封闭立场池选择 2–3 席（默认 3 席：`example` 举例应用派、`skeptic` 质疑反例派、`boundary` 方法边界派），禁止学生通过自由 Prompt 改写角色边界。
- 实现「AI 多席自动互辩 + 学生随时插话（`cue` / `@席位` / 暂停）」的步进式后台编排与实时推送：每席发言为独立持久化步骤并通过 SSE/降级轮询即时展示；学生任意时刻插话或暂停都会立即吊销旧 `job_token`、丢弃迟到生成并围绕学生新观点推进。
- 引入双阶段独立审校门控：每轮自动互辩末尾执行 1 步独立轻核查与分歧收束（拦截明显数学/事实错误或越界），结题时执行完整对抗审校生成带共识/分歧标注与引文校验的结论卡。
- 严格遵守桂子问津证据边界与多用户隔离：圆桌讨论过程与 AI 席位发言永不写入 `learning_evidence`、`quiz_attempts`、个人 BKT 训练集或 RSI 晋升池；结论卡仅引用真实 `human_turn_ids` 和 `chapter_sources` 检索片段，提供一键转入「津津陪学」与「独立核查（`/checks`）」的出口，并在诊断证据中作为只读活动摘要追溯。
- 在项目工作区新增 `/learning/projects/[pathId]/roundtable` 页面及入口链接，同时在 `deeptutor/api/main.py` 注册持久化后台 Worker。

### Out of Scope（本变更明确不做）

- 不开放学生自定义席位 System Prompt 或跨项目、跨账号共享圆桌会话。
- 不将圆桌发言计入独立掌握证明、个人 BKT 拟合样本或 RSI 策略评估样本。
- 不引入实时语音辩论、多人联机圆桌或独立的 `ActionGovernor`/R-01..R-10 通用引擎。

## Capabilities

### New Capabilities
- `wenjin-roundtable`: 项目内多视角圆桌研讨能力，包含封闭立场席位池、步进式 AI 自动互辩与学生随时插话（令牌防并发）、每轮轻核查与结题对抗审校结论卡、资料版本失效校验，以及与陪学/核查/诊断活动栏的严格证据隔离衔接。

### Modified Capabilities
<!-- None: no existing specs under openspec/specs/ are being modified. -->

## Impact

- **后端领域与持久化**：新增 `deeptutor/learning/roundtable.py`（模型、PostgreSQL 表 `wenjin_roundtables`、步进 `worker`、审校器与 `handoff`）；修改 `deeptutor/api/main.py`（注册并优雅停机 `roundtable_worker`）、`deeptutor/api/routers/mastery_path.py`（新增圆桌 REST + SSE 路由）、`deeptutor/learning/project_continuity.py`（接入圆桌 `handoff`）、`deeptutor/learning/diagnostic_datasets.py`（新增只读 `roundtable_activity` 视图）。
- **前端路由与组件**：新增 `web/app/(workspace)/learning/projects/[pathId]/roundtable/page.tsx` 与 `web/components/learning/Roundtable.tsx`（复用 `web/lib/visible-event-stream.ts` 与 `web/lib/learning-project-api.ts`）；修改 `web/components/learning/LearningProject.tsx`（项目导航与章节菜单挂载入口）。
- **测试与校验**：新增后端单元/PostgreSQL 集成/双账号隔离测试（`tests/capabilities/test_roundtable.py`、`tests/multi_user/test_roundtable_isolation.py`）与前端组件测试（`web/tests/roundtable.spec.tsx`），同步验证前端契约与路由测试。
