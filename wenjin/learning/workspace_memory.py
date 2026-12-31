"""Project-scoped continuity. Practice data is never assessment evidence."""

from __future__ import annotations

from dataclasses import asdict
import time
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from wenjin.learning import check_cycles, learning_support, policy
from wenjin.learning.companion import Confirmation, Identifier, Operation, Revision
from wenjin.learning.models import PendingQuestion
from wenjin.learning.strategy_effects import rows


class Profile(Operation):
    revision: Revision
    prior_knowledge: str = Field(max_length=2000)
    preferences: str = Field(max_length=2000)
    time_budget: str = Field(max_length=2000)
    confirmed: Confirmation

    def apply(self, store, project):
        fields = self.model_dump(exclude={"revision", "confirmed"})
        result = learning_support.edit_profile(
            store, project, fields, self.revision, require_idle=True
        )
        return {"revision": result["source_revision"]}


class BookmarkRequest(Operation):
    revision: Revision
    objective_id: Identifier
    action: Literal["save", "resume", "forget"]
    confirmed: Confirmation


class Bookmark(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    scope: str
    material_revision: int
    saved_at: float
    question: PendingQuestion
    hint: str
    history: list[dict[str, str]] = Field(min_length=1, max_length=9)
    stage: str
    attempts: int = Field(ge=0)
    misses: int = Field(ge=0)
    help_count: int = Field(ge=0)


def bookmarks(store, progress):
    result = {}
    for objective, raw in store.practice_bookmarks(progress.book_id).items():
        kp = policy.find_knowledge_point(progress, objective)[0]
        try:
            note = Bookmark.model_validate_json(raw)
        except ValidationError:
            continue
        q = note.question
        if (
            kp
            and note.scope == check_cycles.objective_scope(kp, progress)
            and note.material_revision == progress.material_revision
            and q.knowledge_point_id == objective
            and q.question_id.startswith("practice_")
            and q.question_type == "open"
            and note.history[0].get("content") == q.prompt
            and all(
                m.get("role") == ("user" if i % 2 else "assistant")
                and set(m) == {"role", "content"}
                for i, m in enumerate(note.history)
            )
        ):
            result[objective] = note
    return result


def bookmark(store, lesson, req):
    from wenjin.learning.workspace_learning import Practice, point_for

    key = req.objective_id

    def apply(tx):
        p = tx.progress
        if p.version != req.revision or p.pending_question:
            raise RuntimeError
        kp = point_for(p, key)
        if req.action == "forget":
            tx.set_practice_bookmark(key, None)
            return
        q = lesson.open_question
        if (
            not lesson.open_mode
            or lesson.objective != key
            or not q
            or q.knowledge_point_id != key
            or lesson.practice_scope != (check_cycles.objective_scope(kp, p), p.material_revision)
        ):
            raise RuntimeError
        saved = Bookmark(
            scope=lesson.practice_scope[0],
            material_revision=p.material_revision,
            saved_at=time.time(),
            question=q,
            hint=lesson.open_hint,
            history=lesson.history,
            **asdict(lesson.practice[key]),
        )
        tx.set_practice_bookmark(key, saved.model_dump_json())

    if req.action != "resume":
        p, _ = store.mutate(lesson.project, apply)
        return {"revision": p.version}
    p = store.load(lesson.project)
    if not p or p.version != req.revision or p.pending_question:
        raise RuntimeError
    saved = bookmarks(store, p).get(key)
    if not saved:
        raise LookupError
    lesson.open_mode = True
    lesson.task = None
    lesson.open_question = saved.question
    lesson.practice_scope = (saved.scope, saved.material_revision)
    lesson.objective = key
    lesson.open_hint = saved.hint
    lesson.history = saved.history
    lesson.seen = [*lesson.seen[-23:], saved.question.prompt]
    lesson.practice[key] = Practice(
        attempts=saved.attempts, misses=saved.misses, help_count=saved.help_count, stage=saved.stage
    )
    return {"revision": p.version, "stage": saved.stage, "history": saved.history}


def learner_context(p):
    profile = p.learner_profile
    return profile_context(profile.model_dump() if profile else {})


def profile_context(profile):
    return {
        key: profile[key][:240]
        for key in ("preferences", "prior_knowledge", "time_budget")
        if profile.get(key)
    }


def mistakes(p, kp, *, now=None):
    """Track missed tasks until a later, distinct independent success in this scope."""
    active = []
    for item in check_cycles.state_for(p, kp, now=now)["evidence"]:
        if item["result"] in ("partial", "incorrect"):
            active.append(item)
        elif item["independent"] and item["result"] == "correct":
            active = [
                a
                for a in active
                if a["at"] >= item["at"]
                or (
                    item["turn_id"]
                    and (a["session_id"], a["turn_id"]) == (item["session_id"], item["turn_id"])
                )
            ]
    return active


def plan(p, data, saved, *, now=None, resume_sessions=None, review_only=False):
    """Overlay current check cycles on the V25 cursor, without changing mastery."""
    now = time.time() if now is None else now
    observations = rows(p)
    route = []
    continuations = []
    due = set()
    deferred = set(p.deferred_objectives)
    for t in policy.due_reviews(p, now=now):
        if t.knowledge_point_id not in deferred:
            due.add(t.knowledge_point_id)
    points = {k.id: k for m in p.modules for k in m.knowledge_points}
    for idx, row in enumerate(data["objectives"]):
        key = row["objective_id"]
        kp = points[key]
        evidence = [o for o in observations if o.objective_id == key]
        wrong = mistakes(p, kp, now=now)
        due_at = row["due_at"]
        ready = row["status"] != "waiting"
        if ready and due_at and due_at <= now:
            due.add(key)
        note = saved.get(key)
        if resume_sessions is not None and not p.pending_question and ready and key not in deferred:
            cp = resume_sessions.get(key)
            if cp:
                continuations.append((cp["updated_at"], "resume_session", key))
            if note:
                continuations.append((note.saved_at, "resume", key))
        row.update(
            independent_correct=sum(
                o.assistance == "independent" and o.result == "correct" for o in evidence
            ),
            assisted_correct=sum(
                o.assistance == "assisted" and o.result == "correct" for o in evidence
            ),
            independent_n=sum(o.assistance == "independent" for o in evidence),
            assisted_n=sum(o.assistance == "assisted" for o in evidence),
            support=learning_support.support_plan(p, key)["label"],
            mistakes=len(wrong),
            saved={
                "at": note.saved_at,
                "stage": note.stage,
                "attempts": note.attempts,
                "hints": note.help_count,
            }
            if note
            else None,
        )
        if p.pending_question and p.pending_question.knowledge_point_id == key:
            priority, kind, reason = 0, "pending", "先完成已登记的核查，再开始新练习。"
        elif not ready or key in deferred:
            continue
        elif key in due:
            priority, kind, reason = 1, "review", "已到复习时间。先独立回忆，再做一道新题。"
        elif wrong:
            priority, kind, reason = (
                2,
                "mistake",
                "上次核查还有缺口。回顾错因后，用一道新题独立验证。",
            )
        elif review_only:
            continue
        elif row["phase"] == "transfer":
            priority, kind, reason = 3, "transfer", "延迟复习已通过，换个情境检验能否迁移。"
        elif note and not row["goal_achieved"]:
            priority, kind, reason = 4, "resume", "这里有保存的练习，可以从上次停下的位置继续。"
        elif not row["goal_achieved"]:
            priority, kind, reason = 5, "study", "按当前目标和学习进度，先尝试这个知识点。"
        else:
            continue
        order = (
            due_at
            if kind == "review" and due_at
            else -note.saved_at
            if kind == "resume"
            else -wrong[-1]["at"]
            if kind == "mistake"
            else 0
        )
        route.append(
            (
                (priority, order, key != data["next_objective_id"], idx),
                dict(action=kind, objective_id=key, objective_name=kp.name, reason=reason),
            )
        )
    route.sort(key=lambda pair: pair[0])
    data["path"] = [step for _, step in route]
    data["reviews_due"] = sum(step["action"] == "review" for step in data["path"])
    if continuations:
        # Preserve the review count even when continuing a topic that is due.
        _, action, oid = max(continuations, key=lambda c: c[:2])
        data["path"] = [
            dict(
                action=action,
                objective_id=oid,
                objective_name=points[oid].name,
                reason="请调用 get_learning_session 读取该知识点的未解问题和提示，再接续教学。"
                if action == "resume_session"
                else "继续最近保存的本机练习。",
            ),
            *(step for step in data["path"] if step["objective_id"] != oid),
        ]
    if data["path"]:
        data["next"] = data["path"][0]
        data["next_objective_id"] = data["next"]["objective_id"]
    elif not p.pending_question:
        data["next"] = dict(
            action="wait",
            objective_name="",
            objective_id="",
            reason="目前没有到期复习或待巩固错题。"
            if review_only
            else "目前没有待办，可以自由练习。",
        )
        data["next_objective_id"] = ""
    return data


def review_list(store, project):
    p = store.load(project)
    if not p or p.pending_question:
        raise RuntimeError
    cards = []
    for module in p.modules:
        for kp in module.knowledge_points:
            for row in mistakes(p, kp):
                interaction = store.get_interaction(project, row["question_id"])
                # V25 numeric receipts predate the explicit final flag.
                if (
                    not interaction
                    or not interaction.result
                    or not interaction.result.get("final", True)
                ):
                    continue
                cards.append(
                    dict(
                        objective_id=kp.id,
                        name=kp.name,
                        prompt=interaction.question.prompt,
                        answer=interaction.user_answer,
                        feedback=row["feedback"],
                        result=row["result"],
                        at=row["at"],
                    )
                )
    return {"revision": p.version, "cards": sorted(cards, key=lambda c: -c["at"])}
