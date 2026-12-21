# Design

## Context

See `proposal.md` for motivation and `specs/wenjin-roundtable/spec.md` for observable behavioral requirements.

Current Wenjin codebase constraints that directly shape this design:
- **Durable background workers**: `deeptutor/api/main.py` already runs 5 PostgreSQL-backed `asyncio.Task` workers (`inquiry_worker`, `training_worker`, `classroom_worker`, `classroom_media_worker`, `classroom_video_worker`) gated on `config_path().exists()`, with graceful cancellation on shutdown.
- **Proven patterns to reuse**:
  - `deeptutor/learning/classroom.py` & `inquiry_jobs.py`: PostgreSQL table keyed by `(scope, project, id)` with `FOR UPDATE SKIP LOCKED`, `lease` + `token` fencing, and `_owner_context(d)` re-entering authenticated user/workspace context before calling `get_llm_config()`.
  - `deeptutor/learning/teach_ai.py`: role-separated structured LLM calls (`payload_with_reasoning_retry` + strict Pydantic `extra="forbid"`), `human_turn_ids` / `source_ids` provenance checks, `handoff(progress)`, and strict isolation from `learning_evidence`.
  - `deeptutor/learning/chapter_sources.py`: workspace-scoped full-text excerpt retrieval across up to 16 project uploads + `material_revision` / outline fingerprint staleness checks.
  - `web/lib/visible-event-stream.ts`: tab-visibility-aware `EventSource` client with automatic polling fallback and zero background tab leaks.
- **Hard invariants**:
  - Every roundtable LLM call uses the owning learner's own `get_llm_config()` (never shared/admin secrets or another user's model).
  - Roundtable state NEVER writes to `learning_evidence`, `quiz_attempts`, `personal_training`, or `strategy_effects`.

## Goals / Non-Goals

**Goals:**
- Deliver real-time multi-seat debate theater ("AI 多席自动互辩 + 学生随时插话") with sub-10s incremental seat card streaming and zero hanging multi-turn HTTP calls.
- Guarantee fencing-token safety so learner interjections, `@seat` targeting, and pauses immediately supersede in-flight AI generations without losing learner input or leaking stale output.
- Enforce per-round independent light review and end-of-session conclusion auditing with verified `human_turn_ids` and `chapter_sources` citations.
- Preserve strict owner/workspace isolation, bounded resource caps, and clean degradation when PostgreSQL or personal LLM configuration is unavailable.

**Non-Goals:**
- Building a generic multi-agent workflow engine (`ActionGovernor` / `TriggerEngine` / arbitrary user-defined agent prompts).
- Persisting roundtable transcripts inside `LearningProgress.state_json` (avoids bloating the main project aggregate).
- Supporting multi-user collaborative roundtables, voice-to-voice debate, or direct mastery/BKT/RSI scoring.

## Decisions

### Decision 1: Storage & Execution Model — Dedicated PostgreSQL Table + Step-by-Step Durable Worker
- **Choice**: Create table `wenjin_roundtables` in PostgreSQL (`scope`, `project`, `id`, `state`, `lease`, `token`, `updated`, `body jsonb`, plus unique `(scope, project, create_request_id)` constraint/index for idempotent create) and register `roundtable_worker(stop)` in `deeptutor/api/main.py`.
- **Rationale**: Each worker tick claims ONE session via `FOR UPDATE SKIP LOCKED` and executes ONE queued step (a single seat utterance, a per-round light review, or a conclusion audit), then verifies `token` before committing and wakes subscribed SSE listeners. This mirrors `classroom.py` page-by-page generation, survives transient disconnects, prevents multi-turn HTTP timeouts, and keeps `mastery_paths.state_json` lean.
- **Alternatives considered**:
  - *Store in `LearningProgress.roundtable_sessions` + synchronous HTTP*: Rejected because a 3–4 step autonomous debate burst takes 15–40s, cannot be interrupted mid-flight by a learner interjection, and risks bloating `state_json`.
  - *Integrate into `TurnEngine` / WebSocket `/ws`*: Rejected because Wenjin structured activities (`classroom`, `teach-ai`, `inquiry`) use project-scoped REST + `visible-event-stream.ts` SSE; adding a new WS capability would couple multi-seat state machines into chat turn replay unnecessarily.

### Decision 2: Fencing-Token Interjection & Step Queue State Machine
- **Choice**: Maintain an ordered `step_queue: list[dict]` and a monotonic `epoch: int` + active `token: str | None` inside `wenjin_roundtables.body`.
- **State flow**:
  ```text
  opening / cue       --> enqueue [seat_1, seat_2, (seat_3), round_review], state="running"
  interject (general) --> append human msg, token=None, lease=0, epoch+=1,
                          replace step_queue=[seat_a, seat_b, round_review], state="running"
  interject (@seat)   --> append human msg, token=None, lease=0, epoch+=1,
                          replace step_queue=[target_seat, round_review], state="running"
  pause               --> token=None, lease=0, epoch+=1, state="paused"
  resume              --> if failed step retryable or step_queue non-empty: state="running"
                          else: state="awaiting_student"
  finish              --> token=None, lease=0, epoch+=1,
                          step_queue=[conclude_audit], state="auditing"
  worker completes    --> verify row.token == claimed_token AND source_signature unchanged;
                          commit utterance/review/conclusion;
                          if step_queue empty:
                            state = "concluded" (if conclude_audit) else "awaiting_student"
                          else:
                            state = "running" (next tick picks next step)
  ```
- **Why**: Revoking `token` in a single `FOR UPDATE` transaction guarantees that an interrupted LLM call finishing 10 seconds later sees `current.token != claimed_token` and discards its result cleanly. Learner messages are committed BEFORE releasing the lock, so they are never lost even if the model subsequently times out.
- **Idempotency**: Every mutating learner action (`create`, `interject`, `cue`, `finish`) accepts a `request_id` (8–120 chars). Duplicate `(request_id, payload_digest)` returns current public view; conflicting payload for the same `request_id` raises `ValueError` (HTTP 409/422).

### Decision 3: Sealed Seat Pool & Role Separation
- **Choice**: Hardcode `SEATS` and `MODERATOR` in `deeptutor/learning/roundtable.py`:
  - Moderator (`jinjin`): 「津津（主持席）」— frames topic (if learner leaves prompt blank), summarizes 1–2 key disagreements at round end, enforces non-mastery guardrails.
  - Sealed debate seats (learner picks 2–3; default all 3):
    - `example`（「举例应用派」）: grounds abstract claims in concrete cases, numbers, or counter-situations.
    - `skeptic`（「质疑反例派」）: probes hidden assumptions, edge cases, and potential flaws in previous seats' or learner's arguments.
    - `boundary`（「方法边界派」）: compares alternative methods, prerequisite conditions, and scope limits.
  - Independent reviewer/auditor (`reviewer` / `concluder`): never plays a debate seat; receives strict Pydantic schemas (`RoundReview`, `ConclusionCard`) and validates every utterance/citation.
- **Anti-injection & isolation**: Every LLM prompt marks topic, materials, inquiry artifact, and prior turns as untrusted data. Debate seats never receive private grading rubrics or hidden answers. `ConclusionCard` requires non-empty `consensus` / `dissent` lists (with explicit `seat_stances` mapping seat ID → `agree | reserve | disagree` + reason), verified `human_turn_ids` (subset of actual human message IDs in session, optional only if learner finished after opening without speaking? Spec requires learner participation or at least 1 completed debate round—when human turns exist, any cited `human_turn_ids` MUST belong to session human turns, and if human turns exist, at least one MUST be cited), and verified `source_ids` (subset of retrieved excerpt IDs).

### Decision 4: Material Grounding & Staleness Enforcement
- **Choice**: On session creation, compute `source_signature` combining the anchored `KnowledgePoint` dump, chapter objective, `progress.material_revision`, inquiry artifact digest (if linked), and `chapter_sources.fingerprint(docs)`. Retrieve up to 12 relevant excerpts via `chapter_sources.retrieve(docs, spec)` (storing only bounded citation metadata + retrieved excerpt IDs, re-reading fresh text within workspace during worker execution and verifying `fingerprint(docs)` before calling the LLM).
- **Staleness handling**: Before executing any worker step and when handling `cue` / `interject` / `resume`, recompute `source_signature`. On mismatch, mark session `stale=True`, stop queueing (`state="stale"`), and emit a non-retrying notice so revoked project uploads are never sent to the model. Historical turns and any already-generated conclusion remain read-only viewable.

### Decision 5: Live Delivery via In-Process Wakeup Hub + SSE (`visible-event-stream.ts`)
- **Choice**: Reuse a lightweight in-process pub/sub channel (extending or paralleling `deeptutor/learning/event_hub.py`, keyed by `(scope, project, roundtable_id)`) paired with `GET /api/mastery-paths/topics/{path_id}/roundtables/{rid}/events` (`text/event-stream`).
- **Frontend**: `Roundtable.tsx` subscribes using `startVisibleEventStream({ url, refresh, onMessage, interval: 2500, enabled: isActive })`. When the tab is hidden, SSE closes automatically; on return/focus or SSE error, it refreshes via `GET /roundtables/{rid}`.
- **Why**: Avoids busy-polling while a debate is idle (`awaiting_student` / `concluded`), gives instant card-by-card rendering during active bursts, and automatically falls back to polling behind restrictive proxies.

### Decision 6: API Surface, Handoff, and UI Integration
- **REST & SSE routes** in `deeptutor/api/routers/mastery_path.py` (prefix `/api/mastery-paths/topics/{path_id}`):
  - `GET /roundtables` — list project roundtables (latest 30).
  - `POST /roundtables` — create session (`objective_id`, `seats`, `prompt`, `inquiry_id`, `artifact_version`, `request_id`).
  - `GET /roundtables/{rid}` — load public view (redacting `owner`, `workspace`, `token`, `lease`, `scope`; including `stale`, `active_step`, `messages`, `round_reviews`, `conclusion`, `sources`).
  - `GET /roundtables/{rid}/events` — SSE stream for active step commits.
  - `POST /roundtables/{rid}/interject` — student message / `@seat` (`text`, `target_seat`, `request_id`).
  - `POST /roundtables/{rid}/cue` — trigger next autonomous multi-seat burst (`request_id`).
  - `POST /roundtables/{rid}/control` — `pause | resume | retry | finish` (`request_id`).
- **Project continuity & diagnostics**:
  - `roundtable.handoff(store, project)` (safe bounded summary: latest 2 sessions, unresolved dissent points, up to 3 human excerpts, explicit non-mastery rule) injected into `deeptutor/learning/project_continuity.py` alongside `teach_ai.handoff` (guarding when PG is unavailable so SQLite-only unit tests keep working).
  - `deeptutor/learning/diagnostic_datasets.py`: add read-only `roundtable_activity` list (session id, objective name, state, human turn count, dissent count, updated_at) completely separate from `rows` / `quality` / BKT training.
- **Frontend**:
  - New page: `web/app/(workspace)/learning/projects/[pathId]/roundtable/page.tsx` rendering `web/components/learning/Roundtable.tsx`.
  - Layout: Seat roster strip (showing stance badge + live "发言中…" indicator for active seat), chronological debate stage with per-round reviewer synthesis/correction callouts, sticky bottom composer with `@席位` quick chips +「随时插话 / 发送」+「继续互辩（Cue）」+「暂停」+「结束并生成结论卡」buttons, and Conclusion Card panel with consensus/dissent breakdown, expandable cited excerpts, and direct links to Jinjin Tutor (`/learning/mastery/{pathId}/sessions?...`) & Independent Checks (`/learning/projects/{pathId}/checks?objective=...`).
  - Entry links added in `web/components/learning/LearningProject.tsx` (project nav bar & `ChapterReader` "More learning modes").

### Decision 7: Resource Caps & Error Handling
- Per-project session cap: `30`.
- Per-workspace active (`running` / `auditing`) cap: `3` (checked under PostgreSQL advisory lock `roundtable-scope:<scope>`).
- Per-session AI utterance cap: `30`; per-session learner message cap: `24`; max learner message length: `4000` chars; max topic prompt: `500` chars.
- Per-step LLM timeout: `110s`; worker lease: `180s`; max automatic retries per step: `1` (clear error + manual `retry` button on failure, never losing learner messages).
- When `config_path().exists()` is False (PostgreSQL not configured): return HTTP `503` with clear Chinese message instead of hanging.

## Risks / Trade-offs

- **[Latency & token cost of 4 LLM calls per burst]** → Mitigated by streaming each seat card immediately on commit (perceived latency = 1 step ~3–6s), bounding burst size to enabled seats (2–3) + 1 light reviewer, enforcing 30 AI-turn cap and 3 active-session cap, and letting learner `@seat` to trigger only 1 seat + 1 light review.
- **[Interrupted LLM call still incurs provider billing]** → Mitigated by revoking `job_token` immediately so stale output never pollutes the UI, cancelling/aborting cleanly where supported, and displaying clear copy that already-dispatched requests may still be billed (consistent with `chapter_review.py`).
- **[PostgreSQL dependency for unit tests and SQLite-only dev setups]** → Mitigated by keeping pure schema/validation/prompt/gating logic testable without PG, running full worker/isolation tests against temporary PG schemas (same fixture pattern as `tests/capabilities/test_classroom.py`), and guarding `handoff()` / `catalogue()` cleanly when PG is unconfigured.
- **[Reviewer hallucinating citations or invalid `human_turn_ids`]** → Mitigated by strict server-side set validation (`source_ids <= retrieved_ids`, `human_turn_ids <= actual_human_ids`), rejecting invalid JSON rather than publishing unverified claims.
- **[Single worker serialization under concurrent multi-user load]** → Acceptable for current single-instance V24 scale (matches `classroom_worker` / `inquiry_worker`); `FOR UPDATE SKIP LOCKED` already makes horizontal worker scaling safe when needed later.

## Migration Plan

- **Database**: `wenjin_roundtables` is auto-created idempotently via `CREATE TABLE IF NOT EXISTS` on first access and worker startup; no destructive schema migration on existing tables.
- **Backup & Restore**: Confirm `scripts/backup_wenjin_release.py` / `pg_dump` automatically includes `wenjin_roundtables` (public schema table) without manual migration steps.
- **Rollback**: Removing the route mount / worker registration cleanly disables new roundtable operations without affecting `mastery_paths`, `learning_evidence`, `personal_training`, or `wenjin_classrooms`.
