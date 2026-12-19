"""Constrained math practice plans. All item identities and inference stay local."""

from __future__ import annotations

import asyncio
from collections import Counter
import json
import time
from typing import Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field, model_validator

from deeptutor.learning import akt_cpu
from deeptutor.learning.goal_contract import assessment_version

INTENTS = {
    "verify": "核查起点",
    "consolidate": "巩固基础",
    "practice": "循序练习",
    "transfer": "迁移挑战",
}
HELP = {"independent": "先独立尝试", "hint": "卡住时可请求提示", "review": "先回顾方法再作答"}
DIFFICULTY = (1, 5, 9)


class Strategy(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    target: int = Field(ge=0, le=7)
    intent: Literal["verify", "consolidate", "practice", "transfer"]
    difficulty: Literal[1, 5, 9]
    low: int = Field(ge=35, le=85)
    high: int = Field(ge=50, le=98)
    count: int = Field(ge=1, le=5)
    scaffold: Literal["independent", "hint", "review"]

    @model_validator(mode="after")
    def valid_range(self):
        if not 10 <= self.high - self.low <= 30:
            raise ValueError("答对概率区间不合理")
        return self


def effects(logs, k):
    """Descriptive feedback only; practice results do not certify independence."""
    rows = [r for r in logs if r["ks"][0] == k and r.get("selection")][-12:]
    result = {}
    for intent in INTENTS:
        group = [r for r in rows if r["selection"]["intent"] == intent]
        if group:
            scored = [r for r in group if r.get("akt") is not None]
            result[intent] = dict(
                n=len(group),
                correct=sum(r["score"] for r in group),
                brier=round(sum((r["akt"] - r["score"]) ** 2 for r in scored) / len(scored), 4)
                if scored
                else None,
            )
    return result


def local_strategy(match, logs):
    recent = [r["score"] for r in logs if r["ks"][0] == match["skill"]][-3:]
    bkt = match["bkt"]
    if not recent:
        intent, difficulty, low, high = "verify", 1, 65, 85
    elif not recent[-1] or (bkt is not None and bkt < 0.4):
        intent, difficulty, low, high = "consolidate", 1, 75, 95
    elif len(recent) == 3 and all(recent) and bkt is not None and bkt >= 0.8:
        intent, difficulty, low, high = "transfer", 9, 45, 70
    else:
        intent, difficulty, low, high = "practice", 5, 60, 80
    return Strategy(
        target=0,
        intent=intent,
        difficulty=difficulty,
        low=low,
        high=high,
        count=5,
        scaffold="hint" if intent == "consolidate" else "independent",
    )


def rank(pool, matches, profile, logs, active, requested=None):
    if not pool:
        return [], None
    by_node = {m["node"]: m for m in matches}
    predictions = {}
    events = [
        (k, row["pid"], row["score"])
        for row in profile["history"] + logs
        if "score" in row
        for k in row.get("ks", [])
    ]
    if events:
        try:
            values = akt_cpu.predict_candidates(
                events, [(q["primary_skill"], q["pid"]) for q in pool]
            )
            predictions = {q["pid"]: v for q, v in zip(pool, values, strict=True)}
        except (ImportError, OSError, RuntimeError, ValueError):
            pass
    selected = []
    coverage = Counter()
    remaining = active["remaining"] if active else 5
    plan = Strategy.model_validate(active["plan"]) if active else None
    for q in pool:
        m = by_node[q["node"]]
        strategy = plan or local_strategy(m, logs)
        prob = predictions.get(q["pid"])
        gap = abs(DIFFICULTY.index(strategy.difficulty) - DIFFICULTY.index(q["difficulty"]))
        # Uncalibrated probabilities are a bounded factor, never a hard gate.
        miss = (
            max(strategy.low / 100 - prob, prob - strategy.high / 100, 0) if prob is not None else 0
        )
        q["score"] = round(q["score"] / ((1 + 0.6 * gap) * (1 + 3 * miss)), 3)
        q["forecast"] = prob
    while pool and len(selected) < remaining:
        q = min(pool, key=lambda x: (coverage[x["node"]], -x["score"], x["pid"]))
        pool.remove(q)
        coverage.update(q.pop("tags"))
        selected.append(q)
    first = next((q for q in selected if q["pid"] == requested), selected[0])
    m = by_node[first["node"]]
    strategy = plan or local_strategy(m, logs)
    evidence = effects(logs, first["primary_skill"])
    if m["prerequisite"]:
        rationale = "先核查这道题涉及的前置知识，再回到学习目标。"
    elif m["due"]:
        rationale = "这个知识点需要复查，换道新题检验之前的理解。"
    elif not m["recent"]:
        rationale = "这个知识点还没有本项目的作答记录，先用新题了解起点。"
    else:
        rationale = "根据近期作答和知识状态，优先选择难度合适的题目。"
    info = dict(
        rationale=rationale,
        **strategy.model_dump(),
        label=INTENTS[strategy.intent],
        help=HELP[strategy.scaffold],
        mode="agent" if active else "local",
        request=active["request"] if active else None,
        remaining=remaining,
        evaluated=len(predictions),
        recalled=len(pool) + len(selected),
        bkt=m["bkt"],
        recent=m["recent"],
        historical=m["value"],
        effects=evidence,
        forecast=first["forecast"],
        skill=first["primary_skill"],
        prediction_status="ok" if predictions else ("unavailable" if events else "cold"),
    )
    return selected, info


def scope(p, grade, objective, surface, digest):
    return dict(
        grade=grade, objective=objective, surface=surface, goal=assessment_version(p), digest=digest
    )


def current(store, p, context, logs):
    if not p.diagnostic_agent_enabled or p.pending_question:
        return None
    from deeptutor.learning.learning_support import support_plan
    from deeptutor.learning.math_teaching import scope_key

    for e in reversed(store.list_events(p.book_id)):
        if e.event_type in {"diagnostic.preference", "plan.rollback"}:
            return None
        if e.event_type != "math.strategy" or e.payload["context"] != context:
            continue
        a = e.payload
        if time.time() - e.created_at > 86400 or a["status"] != "applied":
            return None
        if not any(
            k.id == a["objective_id"] and scope_key(k) == a["objective_scope"]
            for mod in p.modules
            for k in mod.knowledge_points
        ):
            return None
        if support_plan(p, a["objective_id"])["mode"] != a["support_mode"]:
            return None
        since = [r for r in logs if r["seq"] > a["after"]]
        if any((r.get("selection") or {}).get("request") != a["request"] for r in since):
            return None
        remaining = a["plan"]["count"] - len(since)
        return dict(a, remaining=remaining) if remaining > 0 else None
    return None


def proposal(store, path_id, grade, objective, surface):
    from deeptutor.learning import diagnostic_agent as agent
    from deeptutor.learning import math_bank
    from deeptutor.learning.diagnostic_summary import math_summary, summary
    from deeptutor.learning.math_teaching import aligned, scope_key

    packet = math_bank.run(store, path_id, grade, None, None, objective, surface, prepare=True)
    if packet.get("active"):
        return {"status": "applied"}
    if not packet.get("options"):
        raise ValueError("当前没有可用的新题，请调整年级或知识点")
    p, options, logs = packet["progress"], packet["options"], packet["records"]
    if not p.diagnostic_agent_enabled:
        return {"status": "disabled"}
    if p.data_origin == "synthetic" or p.pending_question or store.get_active_interaction(path_id):
        return {"status": "not_applicable"}
    try:
        config = agent.personal_config()
    except Exception:
        config = None
    if not config:
        return {"status": "unconfigured"}
    points = {
        k.name: k
        for m in p.modules
        for k in m.knowledge_points
        if not objective or k.id == objective
    }
    options = [m for m in options if m["source"] in points][:8]
    if not options:
        return {"status": "not_applicable"}
    valid = aligned(p, logs)
    body = {
        "grade": {"七年级": 7, "八年级": 8, "九年级": 9}[grade],
        "surface": surface,
        "targets": [],
    }
    for index, m in enumerate(options):
        kp = points[m["source"]]
        same = [r for r in valid if r["objective"] == kp.id and r["ks"][0] == m["skill"]]
        data = summary(p, kp, store)
        if same:
            data["math"] = math_summary(same[-1], same)
        data.update(
            target=index,
            prerequisite=m["prerequisite"],
            due=m["due"],
            history_p=m["value"],
            history_age_months=m["age_months"],
            bank_bkt_default=m["bkt"],
            available=min(5, m["available"]),
            levels=m["levels"],
            recent=effects(same, m["skill"]),
        )
        body["targets"].append(data)
    audit = dict(request=uuid.uuid4().hex, trigger="selection", status="failed", fields=[])
    instruction = (
        "为学生选一轮数学练习。仅从 targets 选一个 target 编号，优先复查近期困难、到期任务或薄弱前置。"
        "difficulty 必须在该目标 levels 内，1基础5进阶9挑战。low/high 为期望答对概率百分数，差10至30。"
        "未测量不等于薄弱，历史可能过时，预测未经校准。recent 为各策略下的练习观察，不能证明因果。"
        "证据少先核查，连续困难先巩固。仅在目标已达成后迁移。尊重帮助偏好，不能撤架或确认掌握。"
        "只返回符合以下结构的 JSON。" + json.dumps(Strategy.model_json_schema(), ensure_ascii=False)
    )
    result = dict(context=packet["context"], after=logs[-1]["seq"] if logs else 0)
    try:
        text = asyncio.run(agent.dispatch(store, p, config, body, instruction, audit, 18))
        audit["status"] = "invalid"
        plan = Strategy.model_validate_json(
            text.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
        )
        m = options[plan.target]
        target = body["targets"][plan.target]
        if plan.difficulty not in m["levels"] or (
            plan.intent == "transfer" and not target["evidence"]["goal_achieved"]
        ):
            raise ValueError("策略超出范围")
        if target["support"]["mode"] == "independent":
            plan.scaffold = "independent"
        elif target["support"]["mode"] == "more_support":
            plan.scaffold = "hint"
        plan.count = min(plan.count, m["available"])
        kp = points[m["source"]]
        result.update(
            plan=plan.model_dump(),
            node=m["node"],
            objective_id=kp.id,
            support_mode=target["support"]["mode"],
            objective_scope=scope_key(kp),
            reason=INTENTS[plan.intent],
        )
        audit["status"] = "applied"
    except TimeoutError:
        audit["status"] = "timeout"
    except Exception:
        if audit["status"] != "invalid":
            audit["status"] = "failed"

    def save(tx):
        if tx.base_revision != p.version or not tx.progress.diagnostic_agent_enabled:
            raise ValueError("项目或授权已变化，请刷新")
        tx.record_math_strategy({**result, **audit})

    store.mutate(path_id, save)
    return {"status": audit["status"]}
