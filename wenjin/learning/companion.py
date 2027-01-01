"""Narrow, model-free V25 operations shared by the local and signed-in companions."""

from __future__ import annotations

import hashlib
import re
import time
from typing import Annotated, ClassVar, Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator

from wenjin.learning import check_cycles, evolution, goal_contract, policy, self_regulation
from wenjin.learning.models import PendingOption, PendingQuestion, TopicMetadata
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


StrategyTemplate = Literal[
    "reason_first", "contrast_first", "self_explain", "plan_first", "boundary_check"
]
RoundtableSeat = Literal["example", "skeptic", "boundary", "transfer"]
ErrorKind = Literal["structural", "deviation", "application", "metacognitive"]


class CheckOption(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)

    label: str = Field(min_length=1, max_length=8)
    body: str = Field(min_length=1, max_length=400)


class MicroSection(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)

    title: str = Field(min_length=1, max_length=120)
    kind: Literal["slide", "whiteboard", "quiz"]
    goal: str = Field(min_length=1, max_length=400)


def _norm_prompt(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "").strip().lower())


def _teaching_strategy_view(p) -> dict:
    assigned = evolution.policy_for_next(p)
    state = p.evolution or {}
    return {
        "version": assigned["version"],
        "template": assigned["template"],
        "name": assigned.get("name", assigned["template"]),
        "instruction": assigned["instruction"].strip(),
        "error_prompt": assigned.get("error_prompt", ""),
        "consent": bool(state.get("consent")),
        "status": str(state.get("status") or ("collecting_evidence" if state.get("consent") else "baseline_only")),
    }


class StartCheck(Project):
    """经学习者确认后启动一轮正式核查。推荐传入新题（prompt + expected_answer + question_type），由后端登记待答题、防重题并开启防泄题保护；学生回复答案后调用 submit_check 直接结算。"""

    read_only = False
    objective_id: Identifier
    revision: Revision | None = None
    prompt: str | None = Field(default=None, min_length=6, max_length=2000)
    question_type: Literal["choice", "short", "open"] = "open"
    expected_answer: str | None = Field(default=None, min_length=1, max_length=1000)
    options: list[CheckOption] | None = Field(default=None, min_length=2, max_length=6)
    explanation: str = Field(default="", max_length=1500)
    request_id: RequestId | None = None
    confirmed: Confirmation

    def run(self, store):
        p = self.load(store)
        kp = policy.find_knowledge_point(p, self.objective_id)[0]
        if kp is None:
            raise LookupError("知识点不存在")

        # Backwards-compatible bare round start when no in-chat question is supplied.
        if self.prompt is None:
            data = check_cycles.start(store, self.project_id, self.objective_id)
            return {
                key: data[key]
                for key in ("pending", "phase", "round_id", "message")
                if key in data
            }

        if not self.expected_answer:
            raise ValueError("聊天内登记核查题必须提供 expected_answer（客观题为标准答案，开放题为评分要点）")
        if self.question_type == "choice":
            if not self.options or len(self.options) < 2:
                raise ValueError("选择题必须提供 2 至 6 个 options（含 label 与 body）")
            labels = [o.label.strip().upper() for o in self.options]
            if len(set(labels)) != len(labels):
                raise ValueError("选择题选项 label 不可重复")

        # Never overwrite an already active pending question.
        if p.pending_question is not None:
            existing = p.pending_question
            return {
                "project_id": self.project_id,
                "objective_id": existing.knowledge_point_id,
                "revision": p.version,
                "question_id": existing.question_id,
                "prompt": existing.prompt,
                "question_type": existing.question_type,
                "pending": True,
                "ready_for_answer": True,
                "message": "已有未完成的核查题，请先完成或放弃该题，不会覆盖原题。",
            }

        from wenjin.learning.diagnosis import project_facts

        norm = _norm_prompt(self.prompt)
        seen_prompts = {
            _norm_prompt(o.context.task_prompt)
            for o in project_facts(p).observations
            if o.context and o.context.task_prompt
        }
        if norm in seen_prompts:
            raise ValueError("该题干与本项目历史核查题重复，请出一道全新题目")

        state = check_cycles.state_for(p, kp)
        assigned = evolution.policy_for_next(p)
        qid = (
            "wbchk_"
            + hashlib.sha256(f"{self.project_id}:{self.request_id}".encode()).hexdigest()[:24]
            if self.request_id
            else "wbchk_" + uuid.uuid4().hex[:24]
        )
        pending = PendingQuestion(
            question_id=qid,
            knowledge_point_id=kp.id,
            module_id=kp.module_id,
            prompt=self.prompt,
            question_type=self.question_type,
            expected_answer=self.expected_answer,
            options=[PendingOption(label=o.label.strip().upper(), body=o.body) for o in (self.options or [])],
            explanation=self.explanation,
            evidence_kind=state["required_evidence_kind"],
            strategy_version=assigned["version"],
        )
        rev = p.version if self.revision is None else self.revision
        progress, interaction, _ = LearningService(store).register_question(
            self.project_id,
            pending,
            session_id="wb_check_" + uuid.uuid4().hex[:12],
            turn_id=self.request_id or uuid.uuid4().hex[:12],
            start_check_revision=rev,
        )
        return {
            "project_id": self.project_id,
            "objective_id": kp.id,
            "objective_name": kp.name,
            "revision": progress.version,
            "question_id": interaction.question.question_id,
            "phase": state["phase"],
            "phase_label": state["phase_label"],
            "required_evidence_kind": state["required_evidence_kind"],
            "question_type": interaction.question.question_type,
            "strategy_version": assigned["version"],
            "pending": True,
            "ready_for_answer": True,
        }


class SubmitCheck(Project):
    """学习者在聊天中回复核查答案后调用。客观题（choice/short）由问津后端确定性判分；开放题（open）传入宿主结构化评估（host_result + feedback）。后端强制校验有提示不算独立，并原子更新 BKT、错题本、延迟复习与策略统计。"""

    read_only = False
    question_id: Identifier
    student_answer: str = Field(min_length=1, max_length=4000)
    hints_used: int = Field(default=0, ge=0, le=20)
    host_result: Literal["correct", "partial", "incorrect"] | None = None
    error_type: ErrorKind | None = None
    feedback: str = Field(default="", max_length=1500)

    def run(self, store):
        from wenjin.learning import workspace_memory
        from wenjin.learning.diagnostic_summary import point_summary

        self.load(store)
        progress, interaction, replayed = LearningService(store).grade_companion_check(
            self.project_id,
            question_id=self.question_id,
            answer=self.student_answer,
            hints_used=self.hints_used,
            host_result=self.host_result,
            error_type=self.error_type,
            feedback=self.feedback,
        )
        kp = policy.find_knowledge_point(progress, interaction.question.knowledge_point_id)[0]
        state = check_cycles.state_for(progress, kp) if kp else {}
        summary = point_summary(progress, kp, store) if kp else {}
        wrong = workspace_memory.mistakes(progress, kp) if kp else []
        res = interaction.result or {}
        return {
            "project_id": self.project_id,
            "objective_id": interaction.question.knowledge_point_id,
            "objective_name": kp.name if kp else "",
            "question_id": interaction.question.question_id,
            "revision": progress.version,
            "replayed": replayed,
            "result": res.get("result", "correct" if res.get("is_correct") else "incorrect"),
            "is_correct": bool(res.get("is_correct")),
            "independent": bool(res.get("independent")),
            "hints_used": int(res.get("hints_used", self.hints_used)),
            "grading_method": res.get("grading_method", "deterministic"),
            "response_time": res.get("response_time", 0.0),
            "feedback": res.get("feedback", ""),
            "explanation": interaction.question.explanation,
            "bkt": summary.get("bkt"),
            "phase": state.get("phase"),
            "phase_label": state.get("phase_label"),
            "next_action": state.get("next_action"),
            "due_at": state.get("due_at"),
            "mistakes_count": len(wrong),
        }


class AbandonCheck(Project):
    """学习者明确同意放弃当前未完成的核查题时调用，解除待答锁定以便继续其他学习。放弃不计为掌握。"""

    read_only = False
    revision: Revision
    confirmed: Confirmation

    def run(self, store):
        p = self.load(store)
        if p.version != self.revision:
            raise RuntimeError("学习记录已变化，请刷新后再确认放弃当前核查")
        if p.pending_question is None:
            return {
                "project_id": self.project_id,
                "revision": p.version,
                "abandoned": False,
                "message": "当前没有未完成的核查题。",
            }
        progress, abandoned = LearningService(store).abandon_active_question(self.project_id)
        return {
            "project_id": self.project_id,
            "revision": progress.version,
            "abandoned": abandoned,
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
        classrooms = [
            {
                "classroom_id": cid,
                "objective_id": item.get("objective_id", ""),
                "title": item.get("title", ""),
                "viewed": len(item.get("completed_indices") or []),
                "total": len(item.get("sections") or []),
                "complete": len(item.get("completed_indices") or []) >= len(item.get("sections") or [])
                and bool(item.get("sections")),
            }
            for cid, item in (p.companion_classrooms or {}).items()
            if isinstance(item, dict)
        ]
        return {
            "project_id": self.project_id,
            "name": planned["name"],
            "revision": planned["revision"],
            "goal": step["goal"],
            "profile": workspace_memory.learner_context(p),
            "teaching_strategy": _teaching_strategy_view(p),
            "pending": planned["pending"],
            "next": planned["next"],
            "next_objective_id": planned["next_objective_id"],
            "path": planned["path"][:10],
            "reviews_due": planned["reviews_due"],
            "mistakes_total": sum(row["mistakes"] for row in objectives),
            "achieved_count": sum(1 for row in objectives if row["goal_achieved"]),
            "saved_bookmarks_count": sum(1 for row in objectives if row.get("saved")),
            "active_sessions_count": len(sessions),
            "roundtables_count": len(p.companion_roundtables or []),
            "active_classrooms": classrooms[:10],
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


MAX_ROUNDTABLES = 30
MAX_CLASSROOMS = 10


class RecordStrategyExposure(Project):
    """记录本次按 RSI 分配的教学策略完成了一次真实教学交付；可选经学习者同意开启 RSI 策略试用或发起候选策略对照。绝不修改成绩或掌握度。"""

    read_only = False
    objective_id: Identifier
    template: StrategyTemplate
    quote: str = Field(min_length=2, max_length=400)
    turn_id: RequestId
    enable_trial: bool = False
    candidate_template: StrategyTemplate | None = None
    hypothesis: str = Field(default="", max_length=600)
    confirmed: Confirmation

    def run(self, store):
        from wenjin.learning import strategy_effects

        p = self.load(store)
        if policy.find_knowledge_point(p, self.objective_id)[0] is None:
            raise LookupError("知识点不存在")

        if self.enable_trial and not (p.evolution or {}).get("consent"):
            p = evolution.set_consent(store, self.project_id, True)

        candidate_note = ""
        if self.candidate_template and (p.evolution or {}).get("consent"):
            valid_obs = [o.observation_id for o in strategy_effects.experiment_rows(p)]
            if not (p.evolution or {}).get("candidate"):
                if len(valid_obs) >= 6:
                    hyp = (
                        self.hypothesis.strip()
                        if len(self.hypothesis.strip()) >= 8
                        else f"尝试以「{evolution.TEMPLATES[self.candidate_template]['name']}」替代当前策略以提升独立核查与延迟留存。"
                    )
                    strategy_effects.propose(
                        store,
                        self.project_id,
                        self.candidate_template,
                        hyp,
                        valid_obs[-6:],
                        session_id="wb_rsi_" + self.project_id[:16],
                        turn_id=self.turn_id,
                    )
                    p = self.load(store)
                    candidate_note = f"已启动候选策略「{self.candidate_template}」对照试用。"
                else:
                    candidate_note = f"当前有效核查样本仅 {len(valid_obs)} 条，需满 6 条后才可开启候选策略对照。"

        recorded_in_trial = False
        if (p.evolution or {}).get("consent"):
            strategy_effects.record_delivery(
                store,
                self.project_id,
                self.objective_id,
                self.template,
                self.quote,
                {
                    "channel": "workbuddy_connector",
                    "session_id": "wb_rsi_" + self.project_id[:16],
                    "turn_id": self.turn_id,
                },
            )
            recorded_in_trial = True
            p = self.load(store)

        return {
            "project_id": self.project_id,
            "objective_id": self.objective_id,
            "revision": p.version,
            "recorded": recorded_in_trial,
            "consent": bool((p.evolution or {}).get("consent")),
            "teaching_strategy": _teaching_strategy_view(p),
            "note": candidate_note
            or (
                "已登记本次教学策略交付。"
                if recorded_in_trial
                else "当前尚未开启 RSI 策略对照试用；如需开启，请学习者确认后传 enable_trial=true。"
            ),
        }


class StrategyReport(Project):
    """查询本项目当前的 RSI 教学策略分配、已记录的交付次数、各策略臂的独立核查/延迟复习表现及可选教学模板。纯程序统计，不调用大模型。"""

    def run(self, store):
        from wenjin.learning import strategy_effects

        p = self.load(store)
        state = p.evolution or {}
        active = state.get("active", {"version": "baseline", "template": "reason_first"})
        candidate = state.get("candidate")
        active_ver = active.get("version", "baseline")
        arms = {
            "active": {
                "version": active_ver,
                "template": active.get("template", "reason_first"),
                "name": evolution.TEMPLATES.get(active.get("template", "reason_first"), {}).get(
                    "name", active.get("template", "reason_first")
                ),
                "metrics": strategy_effects.metrics(p, active_ver),
            }
        }
        if candidate and candidate.get("version"):
            cand_ver = candidate["version"]
            arms["candidate"] = {
                "version": cand_ver,
                "template": candidate.get("template", ""),
                "name": evolution.TEMPLATES.get(candidate.get("template", ""), {}).get(
                    "name", candidate.get("template", "")
                ),
                "status": candidate.get("status", "trial"),
                "hypothesis": candidate.get("hypothesis", ""),
                "metrics": strategy_effects.metrics(p, cand_ver),
            }
        verified_eps = strategy_effects.episodes(p, verified=True)
        exploratory_eps = strategy_effects.episodes(p, verified=False)
        return {
            "project_id": self.project_id,
            "revision": p.version,
            "consent": bool(state.get("consent")),
            "protocol": state.get("protocol", ""),
            "status": state.get("status", "baseline_only"),
            "min_per_arm": strategy_effects.MIN_PER_ARM,
            "exposures_count": len(state.get("exposures") or []),
            "verified_episodes_count": len(verified_eps),
            "exploratory_episodes_count": len(exploratory_eps),
            "teaching_strategy": _teaching_strategy_view(p),
            "arms": arms,
            "available_templates": [
                {
                    "template": key,
                    "name": val.get("name", key),
                    "instruction": val["instruction"],
                }
                for key, val in evolution.TEMPLATES.items()
            ],
        }


class SaveRoundtable(Project):
    """在学习者明确确认后保存一场轻量化多视角圆桌研讨记录与结论卡（封闭 4 席位：example/skeptic/boundary/transfer，2-3 席）。严格不计入掌握度、BKT 或 RSI 策略证据。"""

    read_only = False
    revision: Revision
    objective_id: Identifier
    request_id: RequestId
    topic_question: str = Field(min_length=4, max_length=500)
    seats: list[RoundtableSeat] = Field(min_length=2, max_length=3)
    consensus: str = Field(min_length=2, max_length=1200)
    disagreements: str = Field(default="", max_length=1200)
    learner_points: list[str] = Field(default_factory=list, max_length=10)
    follow_up_questions: list[str] = Field(default_factory=list, max_length=5)
    confirmed: Confirmation

    def run(self, store):
        from wenjin.learning.roundtable import NON_MASTERY_DISCLAIMER, SEATS

        if len(set(self.seats)) != len(self.seats):
            raise ValueError("圆桌席位不可重复，请选择 2 至 3 个不同立场席位")
        self.load(store)
        clean_points = [x.strip()[:300] for x in self.learner_points if str(x).strip()]
        clean_followups = [x.strip()[:300] for x in self.follow_up_questions if str(x).strip()]
        fingerprint = {
            "objective_id": self.objective_id,
            "topic_question": self.topic_question,
            "seats": list(self.seats),
            "consensus": self.consensus,
            "disagreements": self.disagreements,
            "learner_points": clean_points,
            "follow_up_questions": clean_followups,
        }

        def apply(tx):
            p = tx.progress
            kp = policy.find_knowledge_point(p, self.objective_id)[0]
            if kp is None:
                raise LookupError("知识点不存在")
            existing = next(
                (r for r in (p.companion_roundtables or []) if r.get("request_id") == self.request_id),
                None,
            )
            if existing is not None:
                existing_fp = {k: existing.get(k) for k in fingerprint}
                if existing_fp != fingerprint:
                    raise ValueError("请求编号已用于其他圆桌研讨记录")
                return existing
            if p.version != self.revision:
                raise RuntimeError("学习记录已变化，请刷新后再保存圆桌结论")
            if len(p.companion_roundtables) >= MAX_ROUNDTABLES:
                raise ValueError("本项目圆桌研讨记录已达上限（30 场）")
            record = {
                "roundtable_id": "rt_" + hashlib.sha256(f"{self.project_id}:{self.request_id}".encode()).hexdigest()[:16],
                "request_id": self.request_id,
                **fingerprint,
                "seat_names": [SEATS[s]["name"] for s in self.seats],
                "objective_name": kp.name,
                "created_at": time.time(),
            }
            p.companion_roundtables.append(record)
            tx.touch()
            tx.emit(
                "companion.roundtable_saved",
                {
                    "roundtable_id": record["roundtable_id"],
                    "objective_id": self.objective_id,
                    "seats": list(self.seats),
                    "basis": "roundtable_discussion",
                },
            )
            return record

        p, record = store.mutate(self.project_id, apply)
        return {
            "project_id": self.project_id,
            "roundtable_id": record["roundtable_id"],
            "objective_id": self.objective_id,
            "revision": p.version,
            "saved": True,
            "disclaimer": NON_MASTERY_DISCLAIMER,
        }


class GetRoundtables(Project):
    """查看本项目已保存的圆桌研讨结论卡，以及官方封闭 4 席位（举例应用/质疑反例/方法边界/迁移变式）和津津主持规范。"""

    objective_id: Identifier | None = None
    limit: int = Field(default=10, ge=1, le=30)

    def run(self, store):
        from wenjin.learning.roundtable import MODERATOR, NON_MASTERY_DISCLAIMER, SEATS

        p = self.load(store)
        if self.objective_id is not None and policy.find_knowledge_point(p, self.objective_id)[0] is None:
            raise LookupError("知识点不存在")
        items = list(reversed(p.companion_roundtables or []))
        if self.objective_id is not None:
            items = [r for r in items if r.get("objective_id") == self.objective_id]
        return {
            "project_id": self.project_id,
            "revision": p.version,
            "total": len(items),
            "roundtables": items[: self.limit],
            "moderator": MODERATOR,
            "seats": list(SEATS.values()),
            "disclaimer": NON_MASTERY_DISCLAIMER,
        }


class SaveClassroomPlan(Project):
    """经学习者确认后为知识点创建对话式微课堂三段式大纲（必须包含 slide 讲解页、whiteboard 分步推导页、quiz 随堂练习页）。微课堂用于循序学习，不替代正式独立核查。"""

    read_only = False
    revision: Revision
    objective_id: Identifier
    request_id: RequestId
    title: str = Field(min_length=2, max_length=120)
    sections: list[MicroSection] = Field(min_length=3, max_length=12)
    confirmed: Confirmation

    def run(self, store):
        missing_kinds = {"slide", "whiteboard", "quiz"} - {s.kind for s in self.sections}
        if missing_kinds:
            raise ValueError("微课堂大纲必须同时包含 slide（讲解）、whiteboard（白板推导）和 quiz（随堂练习）三类页面")
        self.load(store)
        serialized_sections = [s.model_dump() for s in self.sections]
        cid = "mc_" + hashlib.sha256(f"{self.project_id}:{self.request_id}".encode()).hexdigest()[:16]

        def apply(tx):
            p = tx.progress
            kp = policy.find_knowledge_point(p, self.objective_id)[0]
            if kp is None:
                raise LookupError("知识点不存在")
            existing = (p.companion_classrooms or {}).get(cid)
            if existing is not None:
                if (
                    existing.get("objective_id") != self.objective_id
                    or existing.get("title") != self.title
                    or existing.get("sections") != serialized_sections
                ):
                    raise ValueError("请求编号已用于其他微课堂大纲")
                return existing
            if p.version != self.revision:
                raise RuntimeError("学习记录已变化，请刷新后再创建微课堂")
            if len(p.companion_classrooms) >= MAX_CLASSROOMS:
                raise ValueError("本项目微课堂数量已达上限（10 节）")
            record = {
                "classroom_id": cid,
                "request_id": self.request_id,
                "objective_id": kp.id,
                "objective_name": kp.name,
                "title": self.title,
                "sections": serialized_sections,
                "current_index": 0,
                "completed_indices": [],
                "quiz_notes": [],
                "created_at": time.time(),
                "updated_at": time.time(),
            }
            p.companion_classrooms[cid] = record
            tx.touch()
            tx.emit(
                "companion.classroom_created",
                {
                    "classroom_id": cid,
                    "objective_id": kp.id,
                    "sections": len(serialized_sections),
                },
            )
            return record

        p, record = store.mutate(self.project_id, apply)
        return {
            "project_id": self.project_id,
            "classroom_id": record["classroom_id"],
            "objective_id": record["objective_id"],
            "revision": p.version,
            "title": record["title"],
            "total": len(record["sections"]),
            "current_index": record["current_index"],
            "sections": record["sections"],
        }


class UpdateClassroomProgress(Project):
    """记录对话式微课堂某页已完成（以及可选的随堂小测作答摘要），用于跨会话接续。随堂练习不替代正式独立核查，不直接写入 BKT 掌握证据。"""

    read_only = False
    revision: Revision
    classroom_id: Identifier
    completed_index: int = Field(ge=0, le=11)
    quiz_response: str | None = Field(default=None, max_length=600)
    quiz_understood: bool | None = None
    confirmed: Confirmation

    def run(self, store):
        self.load(store)

        def apply(tx):
            p = tx.progress
            record = (p.companion_classrooms or {}).get(self.classroom_id)
            if record is None:
                raise LookupError("微课堂不存在")
            if p.version != self.revision:
                raise RuntimeError("学习记录已变化，请刷新后再更新微课堂进度")
            sections = record.get("sections") or []
            if self.completed_index >= len(sections):
                raise ValueError("页码超出微课堂大纲范围")
            done = set(record.get("completed_indices") or [])
            done.add(self.completed_index)
            record["completed_indices"] = sorted(done)
            next_idx = next((i for i in range(len(sections)) if i not in done), len(sections))
            record["current_index"] = next_idx
            if self.quiz_response is not None or self.quiz_understood is not None:
                notes = record.setdefault("quiz_notes", [])
                notes.append(
                    {
                        "index": self.completed_index,
                        "response": (self.quiz_response or "")[:600],
                        "understood": self.quiz_understood,
                        "at": time.time(),
                    }
                )
                if len(notes) > 30:
                    del notes[:-30]
            record["updated_at"] = time.time()
            tx.touch()
            tx.emit(
                "companion.classroom_progressed",
                {
                    "classroom_id": self.classroom_id,
                    "completed_index": self.completed_index,
                    "viewed": len(done),
                    "total": len(sections),
                },
            )
            return record

        p, record = store.mutate(self.project_id, apply)
        total = len(record["sections"])
        viewed = len(record["completed_indices"])
        complete = viewed >= total and total > 0
        return {
            "project_id": self.project_id,
            "classroom_id": self.classroom_id,
            "objective_id": record["objective_id"],
            "revision": p.version,
            "viewed": viewed,
            "total": total,
            "next_index": None if complete else record["current_index"],
            "next_section": None if complete else record["sections"][record["current_index"]],
            "complete": complete,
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
    "submit_check": SubmitCheck,
    "abandon_check": AbandonCheck,
    "record_strategy_exposure": RecordStrategyExposure,
    "get_strategy_report": StrategyReport,
    "save_roundtable": SaveRoundtable,
    "get_roundtables": GetRoundtables,
    "save_classroom_plan": SaveClassroomPlan,
    "update_classroom_progress": UpdateClassroomProgress,
}
