"""Narrow, model-free V25 operations shared by the local and signed-in companions."""

from __future__ import annotations

import hashlib
import time
from typing import Annotated, ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from wenjin.learning import check_cycles, goal_contract, policy, self_regulation
from wenjin.learning.models import TopicMetadata
from wenjin.learning.scheduler import review_sort_key
from wenjin.learning.service import LearningService
from wenjin.learning.storage import LearningStore
from wenjin.learning.topic_generation import materialize_modules
from wenjin.learning.wenjin import objective_evidence

Identifier = Annotated[str, Field(min_length=1, max_length=200, pattern=r"^[\w-]+$")]
RequestId = Annotated[str, Field(min_length=8, max_length=100, pattern=r"^[a-zA-Z0-9_-]+$")]
Revision = Annotated[int, Field(ge=0)]
Confirmation = Annotated[Literal[True], Field(description="仅在学习者明确同意这次操作后传 true")]


class Operation(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)
    read_only: ClassVar[bool] = True

    @field_validator("confirmed", mode="before", check_fields=False)
    @classmethod
    def check_confirmation(cls, value):
        if value is not True:
            raise ValueError("仅接受学习者明确授权后的布尔值 true")
        return value

    def run(self, store: LearningStore) -> dict:
        raise NotImplementedError


class ListProjects(Operation):
    """接续上次学习、询问进度或系统学习时先调用。按最近更新列出当前空间的项目，匹配唯一项目后再读取 get_learning_dashboard。"""

    offset: int = Field(default=0, ge=0)

    def run(self, store):
        rows = store.list_topic_snapshots(status="active")
        return {
            "total": len(rows),
            "projects": [
                dict(project_id=p.book_id, name=policy.path_display_name(p), revision=p.version)
                for p, *_ in rows[self.offset : self.offset + 30]
            ],
        }


class Project(Operation):
    project_id: Identifier

    def load(self, store):
        p = store.load(self.project_id)
        if p is None:
            raise LookupError("找不到学习项目")
        return p


class CreateProject(Operation):
    """学习者同意后创建含 1 至 7 个知识点的项目。每次新建使用新的 request_id，重试沿用原值。"""

    read_only = False
    name: str = Field(min_length=1, max_length=100)
    goal: str = Field(min_length=1, max_length=500)
    objectives: list[Annotated[str, Field(min_length=1, max_length=100)]] = Field(
        min_length=1, max_length=7
    )
    request_id: RequestId
    confirmed: Confirmation

    def project_id(self):
        return (
            "topic_" + hashlib.sha256(("wenjin-mcp/" + self.request_id).encode()).hexdigest()[:32]
        )

    def run(self, store):
        return self.create(store)

    def create(self, store, *, initialize=None, types=None):
        if len(set(self.objectives)) != len(self.objectives):
            raise ValueError("知识点不可重复")
        project = self.project_id()
        p = store.load(project)
        if p is None:
            modules = materialize_modules(
                project,
                [
                    {
                        "name": self.name,
                        "knowledge_points": [
                            {"name": name, "type": (types or {}).get(name, "concept")}
                            for name in self.objectives
                        ],
                    }
                ],
                strict=True,
            )
            p = LearningService(store).create_topic(
                project,
                name=self.name,
                modules=modules,
                metadata=TopicMetadata(path_id=project, goal=self.goal),
                sources=[],
                initialize=initialize,
            )
        else:
            if initialize is not None:
                raise RuntimeError("迁移项目已存在，请重试以核对回执")
            topic = store.get_topic(project, progress=p)
            if (
                p.name != self.name
                or topic.metadata.goal != self.goal
                or [k.name for m in p.modules for k in m.knowledge_points] != self.objectives
            ):
                raise ValueError("请求编号已用于其他项目")
        return dict(project_id=project, revision=p.version, name=p.name)


class NextStep(Project):
    """接续项目。返回目标、建议、待答状态、复习时间及最近一次学习者自述。自述不代表成绩。"""

    def run(self, store):
        return self.snapshot(store, self.load(store))

    def snapshot(self, store, p):
        now = time.time()
        step = policy.next_objective(p, now=now)
        goal = goal_contract.active(p)
        topic = store.get_topic(self.project_id, progress=p)
        tasks = sorted(policy.reviewable_tasks(p), key=lambda t: review_sort_key(t, now=now))
        note = p.process_notes[-1] if p.process_notes else None
        return {
            "project_id": self.project_id,
            "name": policy.path_display_name(p),
            "revision": p.version,
            "goal": {
                "confirmed": bool(goal),
                "level": goal.level if goal else None,
                "summary": goal.summary if goal else topic.metadata.goal[:500],
            },
            "next": {
                "action": step.action,
                "objective_id": step.knowledge_point_id,
                "objective_name": step.knowledge_point_name,
                "reason": step.reason if not p.pending_question else "请在原学习会话中继续待答题。",
            },
            "pending": bool(p.pending_question),
            "last_self_report": {"kind": note.kind, "text": note.text, "next_step": note.next_step}
            if note
            else None,
            "reviews_due": sum(t.due_at <= now for t in tasks),
            "reviews": [
                dict(objective_id=t.knowledge_point_id, due_at=t.due_at, due=t.due_at <= now)
                for t in tasks[:10]
            ],
        }


class ConfirmGoal(Project):
    """仅在学习者明确确认目标原文和程度后调用。程度为理解、应用或迁移。用最新 revision，重试复用 request_id。"""

    read_only = False
    revision: Revision
    level: Literal["understand", "apply", "transfer"]
    summary: str = Field(min_length=1, max_length=1500)
    request_id: RequestId
    confirmed: Confirmation

    def run(self, store):
        self.load(store)
        data = goal_contract.confirm(
            store,
            self.project_id,
            revision=self.revision,
            level=self.level,
            summary=self.summary,
            request_id=self.request_id,
        )
        return dict(
            revision=data["source_revision"], status=data["status"], progress=data["progress"]
        )


class SaveNote(Project):
    """保存学习者确认过的计划、监控、反思或调整。只写自述，不计成绩。重试复用 request_id。"""

    read_only = False
    revision: Revision
    request_id: RequestId
    kind: Literal["plan", "monitor", "reflect", "adjust"]
    text: str = Field(min_length=1, max_length=1500)
    next_step: str = Field(default="", max_length=600)
    confirmed: Confirmation

    def run(self, store):
        self.load(store)
        data = self_regulation.record(
            store,
            self.project_id,
            self.revision,
            self.request_id,
            self.kind,
            self.text,
            self.next_step,
        )
        return dict(revision=data["source_revision"], saved=True, basis="learner_self_report")


class CheckSummary(Project):
    """展示或刷新学习进度卡片，分页查看知识点、证据缺口和核查状态。到期时间为 Unix 秒。不会返回原始答卷。"""

    offset: int = Field(default=0, ge=0)

    def run(self, store):
        return self.snapshot(self.load(store), limit=20)

    def snapshot(self, p, *, limit: int | None):
        points = [k for m in sorted(p.modules, key=lambda m: m.order) for k in m.knowledge_points]
        rows = []
        end = self.offset + limit if limit is not None else None
        for k in points[self.offset : end]:
            state = check_cycles.state_for(p, k)
            evidence = objective_evidence(p, k)
            rows.append(
                {
                    key: state[key]
                    for key in (
                        "objective_id",
                        "objective_name",
                        "phase",
                        "status",
                        "due_at",
                        "completed_cycles",
                        "required_evidence_kind",
                    )
                }
                | {
                    key: evidence[key]
                    for key in (
                        "goal_achieved",
                        "missing",
                        "latest_result",
                        "latest_assistance",
                        "independent_successes",
                        "assisted_successes",
                    )
                }
            )
        step = policy.next_objective(p, now=time.time())
        goal = goal_contract.active(p)
        return dict(
            project_id=self.project_id,
            revision=p.version,
            name=policy.path_display_name(p),
            level=goal.level if goal else None,
            next_objective_id=step.knowledge_point_id,
            pending=bool(p.pending_question),
            offset=self.offset,
            total=len(points),
            objectives=rows,
        )


class Diagnosis(Project):
    """查询一个知识点的 V25 BKT 估计、近期表现和支持建议。样本不足时不可据此断言掌握。"""

    objective_id: Identifier

    def run(self, store):
        from wenjin.learning.diagnostic_summary import point_summary

        p = self.load(store)
        kp = policy.find_knowledge_point(p, self.objective_id)[0]
        if kp is None:
            raise LookupError("知识点不存在")
        data = point_summary(p, kp, store)
        return {
            "objective_id": kp.id,
            "revision": p.version,
            **{key: data[key] for key in ("evidence", "recent_native", "bkt", "support", "review")},
        }


class StartCheck(Project):
    """学习者要求核查后启动或接续一轮，已有待答题优先。此操作不出题、不判分，聊天练习不能充当正式答卷。"""

    read_only = False
    objective_id: Identifier
    confirmed: Confirmation

    def run(self, store):
        self.load(store)
        data = check_cycles.start(store, self.project_id, self.objective_id)
        return {
            key: data[key] for key in ("pending", "phase", "round_id", "message") if key in data
        }


MAX_COMPANION_SESSIONS = 20
SESSION_FIELDS = (
    "objective_id",
    "activity",
    "stage",
    "topic_focus",
    "last_prompt",
    "learner_response_summary",
    "hints_given",
    "unresolved_question",
    "next_step",
    "source_client",
)


def _valid_companion_sessions(p) -> dict[str, dict]:
    """Return only session checkpoints matching current objective scopes & material revision."""
    points = {k.id: k for m in p.modules for k in m.knowledge_points}
    valid: dict[str, dict] = {}
    for objective_id, raw in (p.companion_sessions or {}).items():
        kp = points.get(objective_id)
        if not kp or not isinstance(raw, dict):
            continue
        if (
            raw.get("objective_scope") != check_cycles.objective_scope(kp, p)
            or raw.get("material_revision") != p.material_revision
        ):
            continue
        valid[objective_id] = {
            "objective_id": kp.id,
            "objective_name": kp.name,
            "activity": str(raw.get("activity") or "tutoring"),
            "stage": str(raw.get("stage") or "practice"),
            "topic_focus": str(raw.get("topic_focus") or ""),
            "last_prompt": str(raw.get("last_prompt") or ""),
            "learner_response_summary": str(raw.get("learner_response_summary") or ""),
            "hints_given": int(raw.get("hints_given") or 0),
            "unresolved_question": str(raw.get("unresolved_question") or ""),
            "next_step": str(raw.get("next_step") or ""),
            "source_client": str(raw.get("source_client") or ""),
            "updated_at": float(raw.get("updated_at") or 0.0),
            "basis": "learning_session_checkpoint",
        }
    return valid


class LearningDashboard(Project):
    """继续上次学习时传 intent="resume"（即使同时问进度、薄弱点和下一步）。用 list_projects 返回的真实 project_id 查进度。若 next.action=resume_session，继续调用 get_learning_session。"""

    offset: int = Field(default=0, ge=0)
    intent: Literal["recommend", "resume", "review"] = Field(
        default="recommend",
        description="包含继续上次就选 resume。仅明确要求复习错题才选 review。其他选 recommend。",
    )

    def run(self, store):
        return self.snapshot(store, self.load(store))

    def snapshot(self, store, p):
        from wenjin.learning import workspace_memory

        summary = CheckSummary(project_id=self.project_id).snapshot(p, limit=None)
        step = NextStep(project_id=self.project_id).snapshot(store, p)
        saved = workspace_memory.bookmarks(store, p) if store.supports_practice_bookmarks() else {}
        sessions = _valid_companion_sessions(p)
        planned = workspace_memory.plan(
            p,
            summary,
            saved,
            review_only=self.intent == "review",
            resume_sessions=sessions if self.intent == "resume" else None,
        )
        objectives = planned["objectives"]
        for row in objectives:
            cp = sessions.get(row["objective_id"])
            row["has_session_checkpoint"] = cp is not None
            if cp is not None:
                row["session_activity"] = cp["activity"]
                row["session_updated_at"] = cp["updated_at"]
        return {
            "project_id": self.project_id,
            "name": planned["name"],
            "revision": planned["revision"],
            "goal": step["goal"],
            "profile": workspace_memory.learner_context(p),
            "pending": planned["pending"],
            "next": planned["next"],
            "next_objective_id": planned["next_objective_id"],
            "path": planned["path"][:10],
            "reviews_due": planned["reviews_due"],
            "mistakes_total": sum(row["mistakes"] for row in objectives),
            "achieved_count": sum(1 for row in objectives if row["goal_achieved"]),
            "saved_bookmarks_count": sum(1 for row in objectives if row.get("saved")),
            "active_sessions_count": len(sessions),
            "supports_bookmarks": store.supports_practice_bookmarks(),
            "last_self_report": None if p.pending_question else step["last_self_report"],
            "offset": self.offset,
            "total": len(objectives),
            "objectives": objectives[self.offset : self.offset + 30],
        }


class LearningSession(Project):
    """查询并恢复上次跨端陪学、我教 AI 或练习的断点接续（含焦点问题、提示次数、未解疑问和下一步）。正式核查进行中自动拦截；不代表掌握度。"""

    objective_id: Identifier | None = None

    def run(self, store):
        from wenjin.learning import workspace_memory

        p = self.load(store)
        if self.objective_id is not None:
            kp = policy.find_knowledge_point(p, self.objective_id)[0]
            if kp is None:
                raise LookupError("知识点不存在")
        if p.pending_question:
            return {
                "project_id": self.project_id,
                "revision": p.version,
                "pending": True,
                "total": 0,
                "sessions": [],
                "local_practice_bookmarks": [],
                "message": "当前有未完成的正式核查，请先完成待答题后再恢复陪学接续。",
            }
        sessions = _valid_companion_sessions(p)
        if self.objective_id is not None:
            items = [sessions[self.objective_id]] if self.objective_id in sessions else []
        else:
            items = sorted(sessions.values(), key=lambda row: row["updated_at"], reverse=True)
        local_marks = []
        if store.supports_practice_bookmarks():
            bookmarks = workspace_memory.bookmarks(store, p)
            for oid, note in bookmarks.items():
                if self.objective_id is not None and oid != self.objective_id:
                    continue
                local_marks.append(
                    {
                        "objective_id": oid,
                        "stage": note.stage,
                        "attempts": note.attempts,
                        "hints": note.help_count,
                        "saved_at": note.saved_at,
                    }
                )
        return {
            "project_id": self.project_id,
            "revision": p.version,
            "pending": False,
            "total": len(items),
            "sessions": items,
            "local_practice_bookmarks": local_marks,
        }


class SaveLearningSession(Project):
    """在学习者明确确认后保存当前跨端陪学/我教 AI 的接续断点（支持 Codex、WorkBuddy 和云端账号共享）。仅记录教学接续，绝不计入成绩或掌握度。"""

    read_only = False
    revision: Revision
    objective_id: Identifier
    request_id: RequestId
    activity: Literal["tutoring", "teach_ai", "practice"] = "tutoring"
    stage: str = Field(default="practice", min_length=1, max_length=60)
    topic_focus: str = Field(min_length=1, max_length=240)
    last_prompt: str = Field(default="", max_length=800)
    learner_response_summary: str = Field(default="", max_length=600)
    hints_given: int = Field(default=0, ge=0, le=20)
    unresolved_question: str = Field(default="", max_length=400)
    next_step: str = Field(default="", max_length=400)
    source_client: str = Field(default="", max_length=60)
    confirmed: Confirmation

    def run(self, store):
        self.load(store)
        fingerprint_payload = {field: getattr(self, field) for field in SESSION_FIELDS}

        def apply(tx):
            p = tx.progress
            kp = policy.find_knowledge_point(p, self.objective_id)[0]
            if kp is None:
                raise LookupError("知识点不存在")
            existing = (p.companion_sessions or {}).get(self.objective_id)
            if existing and existing.get("request_id") == self.request_id:
                existing_payload = {field: existing.get(field) for field in SESSION_FIELDS}
                if existing_payload != fingerprint_payload:
                    raise ValueError("请求编号已用于其他教学接续记录")
                return existing
            for oid, entry in (p.companion_sessions or {}).items():
                if oid != self.objective_id and entry.get("request_id") == self.request_id:
                    raise ValueError("请求编号已用于其他知识点的教学接续记录")
            if p.version != self.revision or p.pending_question:
                raise RuntimeError("学习记录已变化或有进行中的正式核查，请刷新后再保存接续")
            if (
                self.objective_id not in p.companion_sessions
                and len(p.companion_sessions) >= MAX_COMPANION_SESSIONS
            ):
                raise ValueError("该项目已保存的接续断点已达上限，请先清理旧接续")
            record = {
                **fingerprint_payload,
                "request_id": self.request_id,
                "objective_scope": check_cycles.objective_scope(kp, p),
                "material_revision": p.material_revision,
                "updated_at": time.time(),
            }
            p.companion_sessions[self.objective_id] = record
            tx.touch()
            tx.emit(
                "companion.session_saved",
                {
                    "objective_id": self.objective_id,
                    "activity": self.activity,
                    "request_id": self.request_id,
                    "basis": "learning_session_checkpoint",
                },
            )
            return record

        p, record = store.mutate(self.project_id, apply)
        return {
            "project_id": self.project_id,
            "objective_id": self.objective_id,
            "revision": p.version,
            "saved": True,
            "basis": "learning_session_checkpoint",
            "updated_at": record["updated_at"],
        }


class ClearLearningSession(Project):
    """在学习者明确确认后清理已保存的教学接续断点（支持按知识点清理或清空该项目全部接续）。不删除正式成绩、掌握证据或学习画像。"""

    read_only = False
    revision: Revision
    objective_id: Identifier | None = None
    clear_all: bool = False
    confirmed: Confirmation

    def run(self, store):
        if bool(self.objective_id) == bool(self.clear_all):
            raise ValueError("请指定单个 objective_id，或将 clear_all 设为 true（不可同时指定）")
        self.load(store)

        def apply(tx):
            p = tx.progress
            if p.version != self.revision or p.pending_question:
                raise RuntimeError("学习记录已变化或有进行中的正式核查，请刷新后再清理接续")
            if self.clear_all:
                removed = len(p.companion_sessions)
                p.companion_sessions = {}
                if store.supports_practice_bookmarks():
                    tx.clear_practice_bookmarks()
            else:
                if policy.find_knowledge_point(p, self.objective_id)[0] is None:
                    raise LookupError("知识点不存在")
                removed = 1 if p.companion_sessions.pop(self.objective_id, None) is not None else 0
                if store.supports_practice_bookmarks():
                    tx.set_practice_bookmark(self.objective_id, None)
            tx.touch()
            tx.emit(
                "companion.session_cleared",
                {
                    "objective_id": self.objective_id,
                    "clear_all": self.clear_all,
                    "removed": removed,
                },
            )
            return removed

        p, removed = store.mutate(self.project_id, apply)
        return {
            "project_id": self.project_id,
            "revision": p.version,
            "cleared": True,
            "removed": removed,
        }


class Mistakes(Project):
    """查看本项目待巩固的错题摘要（含原题、学生作答和反馈，不含参考答案）。当前有未完成正式核查时自动拦截，避免泄题。"""

    objective_id: Identifier | None = None
    limit: int = Field(default=10, ge=1, le=20)

    def run(self, store):
        from wenjin.learning import workspace_memory

        p = self.load(store)
        if self.objective_id is not None:
            kp = policy.find_knowledge_point(p, self.objective_id)[0]
            if kp is None:
                raise LookupError("知识点不存在")
        if p.pending_question:
            return {
                "project_id": self.project_id,
                "revision": p.version,
                "pending": True,
                "total": 0,
                "mistakes": [],
                "message": "当前有未完成的正式核查，请先完成待答题后再回顾错题。",
            }
        data = workspace_memory.review_list(store, self.project_id)
        cards = data["cards"]
        if self.objective_id is not None:
            cards = [c for c in cards if c["objective_id"] == self.objective_id]
        items = [
            {
                "objective_id": c["objective_id"],
                "objective_name": c["name"],
                "prompt": str(c["prompt"])[:800],
                "learner_answer": str(c["answer"] or "")[:500],
                "feedback": str(c["feedback"] or "")[:600],
                "result": c["result"],
                "occurred_at": c["at"],
            }
            for c in cards[: self.limit]
        ]
        return {
            "project_id": self.project_id,
            "revision": data["revision"],
            "pending": False,
            "total": len(cards),
            "mistakes": items,
        }


class UpdateLearningProfile(Project):
    """在学习者明确确认后保存已有基础、讲解偏好或可用时间。只更新自述画像，不计入掌握度；正式核查进行中禁止修改。"""

    read_only = False
    revision: Revision
    prior_knowledge: str | None = Field(default=None, max_length=2000)
    preferences: str | None = Field(default=None, max_length=2000)
    time_budget: str | None = Field(default=None, max_length=2000)
    confirmed: Confirmation

    def run(self, store):
        from wenjin.learning import learning_support, workspace_memory

        self.load(store)
        fields = {
            key: value
            for key in ("prior_knowledge", "preferences", "time_budget")
            if (value := getattr(self, key)) is not None
        }
        if not fields:
            raise ValueError("至少需要提供一项学习画像信息")
        data = learning_support.edit_profile(
            store, self.project_id, fields, self.revision, require_idle=True
        )
        return {
            "project_id": self.project_id,
            "revision": data["source_revision"],
            "saved": True,
            "basis": "learner_self_report",
            "profile": workspace_memory.profile_context(data["self_report"]),
        }


OPERATIONS = {
    "list_projects": ListProjects,
    "create_project": CreateProject,
    "get_next_step": NextStep,
    "get_learning_dashboard": LearningDashboard,
    "get_learning_session": LearningSession,
    "save_learning_session": SaveLearningSession,
    "clear_learning_session": ClearLearningSession,
    "get_mistakes": Mistakes,
    "confirm_goal": ConfirmGoal,
    "save_learning_note": SaveNote,
    "update_learning_profile": UpdateLearningProfile,
    "get_check_summary": CheckSummary,
    "get_diagnosis": Diagnosis,
    "start_check": StartCheck,
}
