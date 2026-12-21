# 桂子问津 · 项目内圆桌研讨（V24）

## 功能范围与入口

1. **前端入口**：
   - 项目导航栏与章节阅读页「更多学习方式」菜单新增「圆桌研讨」入口，进入 `/learning/projects/[pathId]/roundtable`（组件见 `web/components/learning/Roundtable.tsx`）。
   - 开场页选择当前项目已有知识点（`objective_id`），可选关联探究任务作品版本（`inquiry_id` + `artifact_version`）与自拟争议议题（留空则由津津围绕知识点与项目资料自动提炼开场题）。
2. **封闭立场席位池与诊断推荐**：
   - 主持人固定为 **津津**（`jinjin`，负责个性化议题提炼、自主席位调度、每轮独立轻核查与分歧收束）。
   - 辩论席位从服务端 4 席封闭立场池任选 2–3 席（默认 3 席）：`example`（举例应用派）、`skeptic`（质疑反例派）、`boundary`（方法边界派）、`transfer`（迁移变式派）。开场前通过只读接口 `GET /roundtables/recommend` 结合知识点类型与已有事实性诊断记录给出推荐配置，禁止通过自由 Prompt 改写席位角色边界。
3. **个性化议题、自主主持与实时推送**：
   - 学生未填写自定义议题时，后台先执行 `frame_topic` 步骤，结合当前知识点、项目资料片段、探究作品（如有）及事实性诊断信号（尚缺能力与近期错题/受助记录，不臆测错因）生成针对性争议开场题，并指派首位发言席位。
   - 多席互辩过程中由 `moderate_turn` 自主主持步骤动态决定下一位发言席位及聚焦问题；在至少 2 席完成交锋且学生尚未表态或核心冲突已充分展开时，可提前收束进入 `round_review` 并结合学生参与度生成针对性邀请（`student_invitation`）。
   - 学生可在任意时刻（含 AI 席位生成途中）提交普通插话、点名 `@席位` 或暂停/恢复/重试/结题；插话与暂停会在同一行锁事务内立即吊销当前 `token` 并递增 `epoch`，丢弃迟到模型输出，确保学生原话不丢失。
4. **双阶段独立审校、定向核查与观察性复盘**：
   - 每轮自动互辩结束后，独立于辩论席执行 1 步 `RoundReview` 轻核查，拦截明显事实/数学错误与越界引用，提炼 1–2 个核心分歧与结合参与度的邀请后停在 `awaiting_student`。
   - 点击「结束并生成结论卡」触发独立结题审校器生成 `ConclusionCard`（区分共识与分歧、提炼 `cognitive_conflicts` 核心认知冲突与 `hypotheses_to_verify` 待验证假设、校验真实 `human_turn_ids` 与 `source_ids` 并附带非掌握声明），支持一键「生成针对分歧的独立核查」（通过 `POST /roundtables/{rid}/start-check` 复用 `check_cycles.start` 发起未做过的新题，严守未完成题目保护与延迟复习门控）以及「带分歧去问津津」。

## 后端 API 与持久化

- **持久化表**：PostgreSQL `wenjin_roundtables`（按 `(scope, project, id)` 隔离，附带 `(scope, project, create_request_id)` 唯一索引保障创建幂等；`FOR UPDATE SKIP LOCKED` + `lease`/`token` 并发控制）。PostgreSQL 未配置时圆桌接口显式返回 HTTP `503`。
- **接口前缀**：`/api/mastery-paths/topics/{path_id}/roundtables`（定义于 `deeptutor/api/routers/mastery_path.py`，路由索引由 `scripts/build_router_index.py` 同步）：
  - `GET /inquiry/catalog`：只读返回项目探究任务与作品版本元数据（不返回 AI 生成作品正文，也不触发 `inquiry.help_exposed` / `assistance_used` 副作用）。
  - `GET /roundtables/recommend`：只读结合知识点类型与事实性诊断证据推荐 2–3 个封闭席位及理由（零写入副作用）。
  - `GET /roundtables`：列出本项目最近 30 场圆桌摘要（与详情统一实时校验 `stale` 与有效状态）。
  - `POST /roundtables`：幂等创建圆桌并入队开场互辩。
  - `GET /roundtables/{rid}`：返回脱敏公开视图（移除内部字段；仅在资料未失效时附带检索片段正文，返回 `completed_round_count` 与 `can_finish`）。
  - `GET /roundtables/{rid}/events`：SSE 事件流（含 `no-cache, no-transform`、`Content-Encoding: identity`、`X-Accel-Buffering: no` 响应头）。
  - `POST /roundtables/{rid}/interject`：学生随时插话或 `@seat` 点名追问。
  - `POST /roundtables/{rid}/cue`：触发下一轮由主持智能体动态调度的有界多席互辩。
  - `POST /roundtables/{rid}/control`：执行 `pause` / `resume` / `retry` / `finish`（`finish` 要求至少完成 1 轮完整互辩与独立审校）。
  - `POST /roundtables/{rid}/tutor-handoff`：将指定未失效圆桌（含 `roundtable_id`、知识点、结论卡版本、认知冲突、待验证假设、学生真实原话与未解决分歧）精准固定到 `project_continuity.py` 的 `roundtable_context` 供津津陪学接续。
  - `POST /roundtables/{rid}/start-check`：复用 `check_cycles.start` 发起针对本次分歧与待验证假设的全新独立核查任务，将 `roundtable_origin` 传入核查上下文且绝不覆盖进行中的 `pending_question`。

## 处理边界与不变量

- **严格证据隔离**：圆桌过程、席位发言与结论卡永不写入 `learning_evidence`、`quiz_attempts`、个人 BKT 训练集或 RSI 策略评估池；诊断中心（`deeptutor/learning/diagnostic_datasets.py` 与 `web/components/learning/DiagnosisCenter.tsx`）仅在独立的只读区块 `roundtable_activity` 与观察性复盘汇总 `roundtable_effectiveness` 中对照圆桌前后的独立核查结果（`pre_check_result` / `post_check_result` / `outcome_signal`），不触碰 `rows`、`quality` 或 RSI 策略晋升状态。
- **账号与模型边界**：所有圆桌与审校调用均在 `_owner_context` 中使用当前登录用户自配模型（`get_llm_config()`）；双账号即使使用相同 `path_id` 也无法互相查看、订阅、插话、控制、结题或带入陪学。
- **资料溯源与失效保护**：复用 `deeptutor/learning/chapter_sources.py` 的工作区资料检索与 `source_signature` 指纹。资料或锚定知识点变更后，详情、历史列表、陪学接续（`roundtable` / `roundtable_context`）与诊断活动摘要统一识别 `stale`，阻断继续送模并将失效圆桌从津津陪学上下文中自动排除；无上传资料项目标记 `topic_only` 并禁止伪造 `source_ids`。
- **资源上限**：单项目最多 30 场圆桌，单工作区最多 3 场并发运行/审校中圆桌，单场最多 30 条 AI 席位发言与 24 条学生插话；常规单步模型超时 110 秒，结题审校超时 180 秒，租约 240 秒，失败后保留历史发言并允许手动重试（已发出的单步请求可能仍产生模型计费）。

## 回归验证入口

在仓库根目录执行以下已验证命令（PostgreSQL 集成测试需本机 PostgreSQL 服务可用）：

```powershell
# 后端代码风格检查
.\.venv\Scripts\ruff.exe check deeptutor\learning\inquiry.py deeptutor\learning\roundtable.py deeptutor\learning\project_continuity.py deeptutor\learning\diagnostic_datasets.py deeptutor\api\main.py deeptutor\api\routers\mastery_path.py tests\capabilities\test_roundtable.py tests\multi_user\test_roundtable_isolation.py

# 后端圆桌单元测试、PostgreSQL 集成、双账号隔离、路由索引及跨模块回归
.\.venv\Scripts\pytest.exe -q -rs tests\capabilities\test_roundtable.py tests\multi_user\test_roundtable_isolation.py tests\api\test_router_loader.py tests\capabilities\test_inquiry_workspace.py tests\capabilities\test_learning_projects.py tests\capabilities\test_teach_ai.py tests\capabilities\test_learning_support.py tests\capabilities\test_personal_training.py

# 文档索引与链接契约检查
.\.venv\Scripts\python.exe -m pytest -q tests\cli\test_docs_contract.py
```

在 `web` 目录执行前端校验与生产独立构建：

```powershell
node ./node_modules/eslint/bin/eslint.js --quiet components/learning/Roundtable.tsx components/learning/DiagnosisCenter.tsx components/learning/LearningProject.tsx
npm.cmd run contracts:check
npm.cmd run typecheck
npm.cmd run test:unit -- tests/roundtable.spec.tsx tests/diagnosis-center.spec.tsx tests/learning-project-state.spec.tsx
node ./node_modules/typescript/bin/tsc -p tsconfig.node-tests.json
node -r ./scripts/register-node-test-aliases.cjs --test ./dist/node-tests/tests/learning-routes.test.js ./dist/node-tests/tests/internal-route-contract.test.js
$env:DEEPTUTOR_NEXT_DIST_DIR = '.next-wenjin-local'; node ./scripts/build.mjs
```
