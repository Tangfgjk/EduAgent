"""Private, purpose-limited teaching decisions with a local audit trail."""

import asyncio
import json
import re
from typing import Literal
from urllib.parse import urlsplit
import uuid

from pydantic import BaseModel, ConfigDict, Field

from deeptutor.learning.goal_contract import active, assessment_version
from deeptutor.multi_user.context import get_current_user_or_none

ACTIONS = {
    "explain": "先回看例题，用自己的话说出每一步的依据。",
    "hint": "卡住时可以点「调整帮助」恢复提示，再试一道新题。",
    "retry": "换一道同类题，先独立写出思路。",
    "prerequisite": "先核查前置知识，再回到当前问题。",
    "teach_back": "尝试向 AI 解释关键条件，并举一个反例。",
    "transfer": "换一个情境检验方法能否迁移。",
    "review": "按复习安排稍后再独立核查。",
}
BASIS = {
    "verify": "当前证据还需要换题核实。",
    "mistake": "最近的练习出现困难，值得复查。",
    "delayed": "需要间隔一段时间再检验能否独立完成。",
    "support": "优先尊重你选定的帮助方式。",
    "progress": "已有独立作答成功记录，可以继续核查。",
    "dependency": "优先考虑前置知识的学习顺序。",
}


class Reply(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: Literal["keep", "reorder"]
    teaching: Literal[
        "explain", "hint", "retry", "prerequisite", "teach_back", "transfer", "review"
    ]
    basis: Literal["verify", "mistake", "delayed", "support", "progress", "dependency"]
    module_order: list[str] = Field(default_factory=list)
    point_order: dict[str, list[str]] = Field(default_factory=dict)


def personal_config():
    from deeptutor.core.identities import is_partner_user_id
    from deeptutor.multi_user.personal_api_models import profiles
    from deeptutor.services.llm.config import LLMConfig
    from deeptutor.services.provider_registry import find_by_name

    user = get_current_user_or_none()
    if (
        not user
        or user.scope.kind != "user"
        or user.scope.user_id != user.id
        or is_partner_user_id(user.id)
    ):
        return None
    entries = profiles()
    if len(entries) != 1:
        return None
    profile = entries[0]
    provider = profile["binding"]
    spec = find_by_name(provider)
    if (
        provider not in {"openai", "deepseek", "anthropic", "gemini", "dashscope", "moonshot"}
        or not spec
    ):
        return None
    key = profile.get("api_key")
    model = profile["models"][0]["model"]
    if not isinstance(key, str) or not key.strip() or not model or key in model:
        return None
    url = profile.get("base_url") or spec.default_api_base_for(spec.default_api_format)
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        return None
    return LLMConfig(
        model=model,
        api_key=key,
        base_url=url,
        binding=provider,
        provider_name=provider,
        provider_mode=spec.mode,
    )


def fields(obj, prefix=""):
    if isinstance(obj, dict) and obj:
        return set().union(*(fields(v, f"{prefix}.{k}" if prefix else k) for k, v in obj.items()))
    if isinstance(obj, list) and obj:
        return set().union(*(fields(v, prefix + "[]") for v in obj))
    return {prefix}


def paused(events):
    return next(
        (
            e.event_type == "plan.rollback"
            for e in reversed(events)
            if e.event_type == "plan.rollback"
            or (e.event_type == "planner.decision" and e.payload.get("action") == "reorder")
        ),
        False,
    )


def status(store, project):
    p = store.load(project)
    if p is None:
        raise LookupError("项目不存在")
    entries = {}
    for event in store.list_events(project):
        data = event.payload
        if event.event_type == "diagnostic.request":
            entries[data["request"]] = dict(data, at=event.created_at, status="unapplied")
        elif event.event_type == "math.strategy":
            entries[data["request"]] = dict(
                {
                    k: data[k]
                    for k in (
                        "request",
                        "trigger",
                        "fields",
                        "provider",
                        "model",
                        "status",
                        "reason",
                    )
                    if k in data
                },
                at=event.created_at,
            )
        elif event.event_type == "planner.decision" and data.get("audit"):
            a = data["audit"]
            entries[a["request"]] = dict(
                **{k: v for k, v in a.items() if k not in {"objective_scope", "goal_version"}},
                at=event.created_at,
                action=data["action"],
                reason=data["reason"],
            )
    try:
        config = personal_config()
    except Exception:
        config = None
    return {
        "enabled": p.diagnostic_agent_enabled,
        "revision": p.version,
        "provider": config.provider_name if config else None,
        "history": list(entries.values())[-20:][::-1],
    }


def preference(store, project, enabled, revision):
    def change(tx):
        if tx.base_revision != revision:
            raise ValueError("学习状态已变化，请刷新后重试")
        tx.progress.diagnostic_agent_enabled = enabled
        tx.emit("diagnostic.preference", {"enabled": enabled})

    store.mutate(project, change)
    return status(store, project)


def options(kp, body):
    mode = body["support"]["mode"]
    choices = ["teach_back", "review"]
    if mode != "more_support":
        choices.append("retry")
    if mode != "independent":
        choices.append("explain")
        if mode == "adaptive":
            choices.append("hint")
    if kp.prerequisite_ids or body.get("math", {}).get("graph", {}).get("prerequisites"):
        choices.append("prerequisite")
    if body["evidence"]["goal_achieved"] and mode != "more_support":
        choices.append("transfer")
    bases = ["verify", "delayed", "support"]
    if "prerequisite" in choices:
        bases.append("dependency")
    if body.get("math", {}).get("recent_bank", {}).get("last_correct") is False:
        bases.append("mistake")
    if body["recent_native"]["independent"]["correct"]:
        bases.append("progress")
    return choices, bases


def validate_reply(reply, body, orders):
    from deeptutor.learning.training_jobs import PlanDecision

    if reply.teaching not in body["choices"] or reply.basis not in body["bases"]:
        raise ValueError("Unavailable teaching option")
    if reply.action == "keep" or orders is None:
        if reply.point_order or reply.module_order:
            raise ValueError("Unexpected custom order")
    if reply.action == "reorder" and not body["can_reorder"]:
        raise ValueError("Reordering disabled")
    decision = PlanDecision(
        action=reply.action, reason=BASIS[reply.basis] + " " + ACTIONS[reply.teaching]
    )
    if reply.action == "reorder" and orders:
        modules, points = orders
        mids = {v: k for k, v in modules.items()}
        kids = {v: k for k, v in points.items()}
        decision.module_order = [mids[m] for m in reply.module_order]
        decision.point_order = {
            mids[m]: [kids[k] for k in ks] for m, ks in reply.point_order.items()
        }
    return decision


async def dispatch(store, p, config, body, instruction, audit, timeout):
    """Only send closed diagnostic projections after a revision and consent check."""
    from deeptutor.services.llm.factory import complete_with_config

    prompt = json.dumps(body, ensure_ascii=False, allow_nan=False)
    if len(prompt) > 32000:
        raise ValueError("诊断摘要过长")
    meta = dict(
        provider=config.provider_name,
        model=config.model
        if re.fullmatch(r"[a-zA-Z0-9_./:-]{1,96}", config.model)
        and not config.model.startswith("sk-")
        else "自定义模型",
        fields=sorted(fields(body)),
        status="failed",
    )

    def record(tx):
        if tx.base_revision != p.version or not tx.progress.diagnostic_agent_enabled:
            raise ValueError("Stale request")
        tx.record_diagnostic_request({**audit, **meta})

    store.mutate(p.book_id, record)
    audit.update(meta)
    return await asyncio.wait_for(
        complete_with_config(
            config,
            prompt=prompt,
            system_prompt=instruction,
            max_retries=0,
            allow_image_fallback=False,
        ),
        timeout=timeout,
    )


async def decide(store, p, kp, *, logs=None, candidate=None, run=None):
    from deeptutor.learning.diagnostic_summary import math_summary, summary, training_summary
    from deeptutor.learning.math_teaching import scope_key

    audit = dict(
        request=uuid.uuid4().hex,
        trigger="practice" if logs else "training",
        fields=[],
        status="unavailable",
    )
    if not p.diagnostic_agent_enabled:
        return None, dict(audit, status="disabled")
    if (
        not kp
        or p.data_origin == "synthetic"
        or p.pending_question
        or store.get_active_interaction(p.book_id)
    ):
        return None, dict(audit, status="not_applicable")
    try:
        config = personal_config()
        if not config:
            return None, dict(audit, status="unconfigured")
        body = summary(p, kp, store)
        orders = None
        if logs:
            body["math"] = math_summary(logs[-1], logs)
            can_move = candidate.action == "reorder"
        else:
            training, modules, points = training_summary(p, run)
            orders = (modules, points)
            body.update(training, focus=points[kp.id])
            can_move = bool(p.current_module_id in modules and p.current_kp_index >= 0)
        body["can_reorder"] = bool(
            can_move and active(p) and not paused(store.list_events(p.book_id))
        )
        body["choices"], body["bases"] = options(kp, body)
        prompt = json.dumps(body, ensure_ascii=False, allow_nan=False)
        if len(prompt) > 32000:
            return None, dict(audit, status="not_applicable")
        instruction = (
            "你是桂子问津的教学决策智能体。仅依据本次摘要选择下一步 teaching 和依据 basis，分别限 choices 与 bases。"
            "决定保持 keep 或调序 reorder。can_reorder 为假只可 keep。数学复查调序仅指提前同章连续遇到困难的后续目标，不传顺序。"
            "若有 outline，调序时 module_order 须列全章节代号，point_order 只包含需重排的章节及其完整知识点代号列表。保留当前任务、已学部分和先修顺序。"
            "旧 AKT 与题库 BKT 均未经校准，预测不等于掌握，未测量不等于错误。近期题库不证明独立作答。"
            "尊重已选帮助方式。策略反馈只是观察数据，不能据此撤架、确认掌握或发布策略。只返回 JSON："
            + json.dumps(Reply.model_json_schema(), ensure_ascii=False)
        )
        text = await dispatch(store, p, config, body, instruction, audit, 18 if logs else 55)
        audit["status"] = "invalid"
        reply = Reply.model_validate_json(
            text.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
        )
        decision = validate_reply(reply, body, orders)
        if logs and decision.action == "reorder":
            decision = candidate.model_copy(
                update={"reason": candidate.reason + " " + decision.reason}
            )
        return decision, dict(
            audit,
            status="applied",
            teaching=reply.teaching,
            objective_scope=scope_key(kp),
            goal_version=assessment_version(p),
        )
    except TimeoutError:
        return None, dict(audit, status="timeout")
    except Exception:
        # Never persist exception bodies, which can contain credentials or echoed responses.
        return None, audit


def advice(store, p, kp, *, latest_trial=None):
    """Only an approved local instruction can cross into the teaching UI."""
    from deeptutor.learning.math_teaching import scope_key

    if not p.diagnostic_agent_enabled or not kp or p.pending_question:
        return None
    event = next(
        (
            e
            for e in reversed(store.list_events(p.book_id, after_revision=max(0, p.version - 1)))
            if e.event_type in {"planner.decision", "plan.rollback", "diagnostic.preference"}
        ),
        None,
    )
    if not event or event.revision != p.version:
        return None
    a = event.payload.get("audit", {})
    if (
        latest_trial is not None
        and a.get("trigger") == "practice"
        and event.payload.get("job_id") != f"bank-{latest_trial}"
    ):
        return None
    if (
        a.get("status") == "applied"
        and a.get("objective_scope") == scope_key(kp)
        and a.get("goal_version") == assessment_version(p)
    ):
        return ACTIONS.get(a.get("teaching"))
