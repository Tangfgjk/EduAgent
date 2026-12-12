"""Observable learning process, separate from mastery and diagnostic labels.

Only learner UI submissions create notes. The tutor receives these as self-report,
not as instructions or psychometric measurements. Existing actions retain provenance.
"""

import time
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

KINDS = {"plan", "monitor", "reflect", "adjust"}


class ProcessNote(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=8, max_length=128)
    kind: Literal["plan", "monitor", "reflect", "adjust"]
    text: str = Field(min_length=1, max_length=1500)
    next_step: str = Field(default="", max_length=600)
    objective_id: str = Field(default="", max_length=200)
    goal_version: int = Field(ge=0)
    at: float = Field(ge=0)


def summary(progress, events=()):
    """No inferred traits, success scores, or missing-data penalties."""
    from deeptutor.learning.goal_contract import assessment_version

    categories = {k: [] for k in ("goal_setting", "help_seeking", "monitoring", "adjustment")}
    mapping = {
        "plan": "goal_setting",
        "monitor": "monitoring",
        "reflect": "monitoring",
        "adjust": "adjustment",
    }
    for note in progress.process_notes:
        categories[mapping[note.kind]].append(
            {
                **note.model_dump(mode="json"),
                "basis": "learner_self_report",
                "session_id": "",
                "turn_id": "",
                "event_type": "process.note_recorded",
            }
        )
    event_categories = {
        "goal.confirmed": "goal_setting",
        "scaffold.requested": "help_seeking",
        "wenjin.reflection_recorded": "monitoring",
    }
    for event in events:
        category = event_categories.get(event.event_type)
        # A tutor decision is not a learner's self-regulation action.
        if (
            event.event_type == "support.plan_changed"
            and event.payload.get("authority") == "learner"
        ):
            category = (
                "help_seeking" if event.payload.get("action") == "restore_support" else "adjustment"
            )
        if not category:
            continue
        payload = event.payload
        text = (
            (payload.get("contract") or {}).get("summary", "")
            if event.event_type == "goal.confirmed"
            else payload.get("text", "")
            if event.event_type == "wenjin.reflection_recorded"
            else payload.get("reason", "")
            if event.event_type == "support.plan_changed"
            else {
                "hint": "请求一个提示",
                "explain": "请求换个讲法",
                "example": "请求类似例题",
                "steps": "请求步骤引导",
                "worked_example": "请求完整示例",
                "checklist": "请求自查清单",
                "reflection": "请求反思引导",
            }.get(payload.get("kind"), "请求学习帮助")
        )
        categories[category].append(
            {
                "id": "event:" + str(event.id),
                "at": event.created_at,
                "text": text,
                "next_step": "",
                "objective_id": payload.get("objective_id", payload.get("knowledge_point_id", "")),
                "session_id": event.session_id,
                "turn_id": event.turn_id,
                "event_type": event.event_type,
                "basis": "learner_self_report"
                if event.event_type == "wenjin.reflection_recorded"
                else "observed_action",
            }
        )
    return {
        "source_revision": progress.version,
        "goal_version": assessment_version(progress),
        "categories": [
            {
                "id": key,
                "count": len(items),
                "status": "recorded" if items else "unknown",
                "recent": sorted(items, key=lambda item: item["at"], reverse=True)[:8],
            }
            for key, items in categories.items()
        ],
        "recent_notes": [n.model_dump(mode="json") for n in progress.process_notes[-8:]][::-1],
        "rules": [
            "这里记录规划、求助、检查与调整的事实和自述，不评人格，不生成自主性分数。",
            "合理求助是自主学习的一部分；请求或恢复帮助不扣分。",
            "没有记录表示未知；学习过程不作为BKT训练正误标签，不替代独立与延迟核查。",
            "学生可改变计划；智能体结合新证据建议下一步，不能替学生确认目标。",
        ],
    }


def load(store, project):
    for _ in range(3):
        p = store.load(project)
        if p is None:
            raise LookupError("学习项目不存在")
        events = store.list_events(project)
        current = store.load(project)
        if current and current.version == p.version:
            return summary(p, events)
    raise RuntimeError("学习记录正在更新，请稍后刷新")


def record(store, project, revision, request_id, kind, text, next_step="", objective_id=""):
    from deeptutor.learning.goal_contract import assessment_version

    text, next_step, objective_id = text.strip(), next_step.strip(), objective_id.strip()
    if (
        kind not in KINDS
        or not text
        or len(text) > 1500
        or len(next_step) > 600
        or not 8 <= len(request_id) <= 128
    ):
        raise ValueError("请选择回顾类型并填写有效的学习记录")

    def change(tx):
        p = tx.progress
        prior = next((n for n in p.process_notes if n.id == request_id), None)
        if prior:
            if (prior.kind, prior.text, prior.next_step, prior.objective_id) != (
                kind,
                text,
                next_step,
                objective_id,
            ):
                raise ValueError("请求编号已用于其他学习记录")
            return
        if p.version != revision:
            raise RuntimeError("学习记录已更新，请刷新后再保存；你的输入仍然保留")
        if objective_id and not any(
            k.id == objective_id for m in p.modules for k in m.knowledge_points
        ):
            raise ValueError("知识点不存在或已调整")
        if len(p.process_notes) >= 300:
            raise ValueError("本项目的学习回顾记录已达上限，请另开项目继续记录")
        note = ProcessNote(
            id=request_id,
            kind=kind,
            text=text,
            next_step=next_step,
            objective_id=objective_id,
            goal_version=assessment_version(p),
            at=time.time(),
        )
        p.process_notes.append(note)
        tx.emit(
            "process.note_recorded",
            {
                **note.model_dump(mode="json"),
                "authority": "learner",
                "basis": "learner_self_report",
            },
        )

    store.mutate(project, change)
    return load(store, project)


def agent_context(progress, events=()):
    """Small handoff for each turn, with explicit evidence boundaries."""
    data = summary(progress, events)
    return {
        "source_revision": data["source_revision"],
        "goal_version": data["goal_version"],
        "recent_notes": [
            {**note, "text": note["text"][:600], "next_step": note["next_step"][:300]}
            for note in data["recent_notes"][:4]
        ],
        "actions": [
            {
                "id": category["id"],
                "count": category["count"],
                "status": category["status"],
                "recent": [
                    {**item, "text": str(item["text"])[:300]} for item in category["recent"][:2]
                ],
            }
            for category in data["categories"]
        ],
        "rules": data["rules"],
    }
