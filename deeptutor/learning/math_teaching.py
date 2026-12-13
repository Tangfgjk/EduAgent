"""Reversible math adaptations with locally enforced evidence constraints."""

import asyncio
from collections import defaultdict
from datetime import date
import logging
import time

from deeptutor.learning import math_bank as bank
from deeptutor.learning.goal_contract import active, assessment_version
from deeptutor.multi_user.context import get_current_user_or_none
from deeptutor.services.workspace.context import current_workspace_id

log = logging.getLogger(__name__)


def scope_key(k):
    from deeptutor.learning.diagnosis import _digest

    return _digest(k.model_dump(mode="json"))


def aligned(p, logs):
    keys = {k.id: scope_key(k) for m in p.modules for k in m.knowledge_points}
    return [
        r
        for r in logs
        if r.get("objective") in keys
        and r.get("objective_scope") == keys[r["objective"]]
        and r.get("goal_version") == assessment_version(p)
    ]


def guidance(p, logs, objective, surface):
    """Only projected to the student's own practice panel."""
    from deeptutor.learning.learning_support import support_plan
    from deeptutor.learning.strategy_effects import rows

    points = {k.id: k for m in p.modules for k in m.knowledge_points}
    valid = aligned(p, logs)
    grouped = defaultdict(list)
    for r in valid:
        grouped[r["objective"]].append(r)
    native = defaultdict(list)
    for o in rows(p):
        if o.context.goal_version == assessment_version(p):
            native[o.objective_id].append(o)
    review = []
    for key, rs in grouped.items():
        last = rs[-1]
        days = (date.today() - date.fromisoformat(last["date"])).days
        if not last["score"] or days >= 3:
            review.append(
                dict(
                    id=key,
                    name=points[key].name,
                    reason="换题复查" if not last["score"] else "已过三天，建议延迟核查",
                )
            )
    for key, attempts in native.items():
        if key not in grouped and attempts[-1].result != "correct":
            review.append(dict(id=key, name=points[key].name, reason="项目任务待核查"))
    for task in p.review_queue:
        if (
            task.knowledge_point_id in points
            and task.due_at <= time.time()
            and not any(x["id"] == task.knowledge_point_id for x in review)
        ):
            review.append(
                dict(
                    id=task.knowledge_point_id,
                    name=points[task.knowledge_point_id].name,
                    reason="已到复习时间",
                )
            )
    if not objective:
        objective = next((r["id"] for r in review), None) or (
            valid[-1]["objective"] if valid else None
        )
    if not objective:
        return dict(review=review)
    support = support_plan(p, objective)
    rs = grouped[objective]
    attempts = native[objective]
    teaches = sum(
        s.get("objective_id") == objective and bool(s.get("report"))
        for s in p.teach_ai_sessions.values()
    )
    suggestion = "先做一道新题核实当前起点，旧成绩仅供参考。"
    if p.pending_question:
        suggestion = "请先完成或暂缓待答任务。"
    elif support["mode"] == "independent":
        suggestion = "按你的选择先独立尝试，需要时可恢复帮助。"
    elif p.learner_profile and p.learner_profile.teaching_strategy == "teach_first" and not rs:
        suggestion = "按你的选择先听讲，准备好后再复查。"
    elif (rs and not rs[-1]["score"]) or (attempts and attempts[-1].result != "correct"):
        suggestion = {
            "teach_ai": "试着用反例解释容易混淆的条件。",
            "classroom": "回看本页例题，逐步解释每一步的依据。",
        }.get(surface, "先解释上一题的思路，遇到困难可以恢复帮助。")
    elif rs or attempts:
        suggestion = "试着向 AI 解释理由，再用不同情境核查。单次答对不会自动减少帮助。"
    return dict(
        objective=objective,
        name=points[objective].name,
        review=review[:5],
        suggestion=suggestion,
        support=support["label"],
        bank_count=len(rs),
        native_count=len(attempts),
        teach_count=teaches,
    )


def choose(p, logs):
    """Advance only a later objective within the same module, protecting current work."""

    from deeptutor.learning.training_jobs import PlanDecision

    def keep(reason):
        return PlanDecision(action="keep", reason=reason)

    if not active(p) or p.pending_question or p.data_origin == "synthetic":
        return keep("先确认学习目标并完成待答任务，暂时保持安排。")
    current = aligned(p, logs)
    if not current or current[-1] != logs[-1]:
        return keep("练习与当前目标未可靠对应，保留原计划。")
    last = current[-1]
    key = last["objective"]
    recent = [r for r in current if r["objective"] == key][-2:]
    if any(
        r["primary"] != last["primary"]
        or r.get("recommendation", {}).get("name", r["primary"]) != r["primary"]
        for r in recent
    ):
        return keep("复查题的主知识点不同，继续观察。")
    if len({r["pid"] for r in recent}) < 2 or any(r["score"] for r in recent):
        return keep("尚无连续两道不同题的同类困难，保持计划。")
    from deeptutor.learning.wenjin import objective_evidence

    for m in p.modules:
        ids = [k.id for k in m.knowledge_points]
        if key not in ids:
            continue
        point = m.knowledge_points[ids.index(key)]
        ev = objective_evidence(p, point)
        if ev["goal_achieved"] or ev["latest_result"] == "correct":
            return keep("本地能力证据与复查表现需要进一步核对，先不调序。")
        if m.id != p.current_module_id:
            return keep("保持当前章节，建议稍后复查。")
        start = p.current_kp_index + 1
        if start < 1 or ids.index(key) <= start:
            return keep("相关内容已学过或就在当前学习位置附近，建议换题复查。")
        for dep in point.prerequisite_ids:
            if dep in ids:
                start = max(start, ids.index(dep) + 1)
        if ids.index(key) <= start:
            return keep("先完成前置知识，保持现有顺序。")
        ids.remove(key)
        ids.insert(start, key)
        return PlanDecision(
            action="reorder",
            module_order=[x.id for x in p.modules],
            point_order={m.id: ids},
            reason="连续两道不同复查题遇到困难，提前同章相关知识点，保留当前任务和先修顺序。",
        )
    return keep("保持原计划。")


def after_answer(store, project, result, enabled):
    from deeptutor.learning.training_jobs import PlanDecision, apply_decision

    if not enabled:
        return dict(action="keep", reason="未启用自动调整，保持原计划。")
    try:
        uid = get_current_user_or_none().id
        from deeptutor.learning.diagnostic_agent import decide, paused

        args = (uid, bank.BATCH, current_workspace_id(), project)
        # Release the read transaction before making a bounded model request.
        with bank.postgres_accounts.connect_raw() as db:
            records = db.execute(
                "select seq,body from math_trials where owner=%s and batch=%s and workspace=%s and project=%s order by seq",
                args,
            ).fetchall()
        if not records or records[-1][0] != result["seq"]:
            return dict(action="keep", reason="已有更新的作答，请刷新。")
        p = store.load(project)
        if p.version != result["project_revision"]:
            return dict(action="keep", reason="学习状态已变化，请刷新。")
        logs = [r for _, r in records]
        candidate = choose(p, logs)
        if candidate.action == "reorder" and paused(store.list_events(project)):
            candidate = PlanDecision(action="keep", reason="尊重你撤销计划的选择，暂停自动调序。")
        current = aligned(p, logs)
        point = next(
            (k for m in p.modules for k in m.knowledge_points if k.id == logs[-1].get("objective")),
            None,
        )
        if not current or current[-1] != logs[-1]:
            point = None
        decision, audit = asyncio.run(
            decide(store, p, point, logs=current or logs, candidate=candidate)
        )
        with bank.postgres_accounts.connect_raw() as db:
            db.execute("select pg_advisory_xact_lock(hashtext(%s))", ("math:" + uid,))
            latest = db.execute(
                "select seq from math_trials where owner=%s and batch=%s and workspace=%s and project=%s order by seq desc limit 1",
                args,
            ).fetchall()
            if (
                not latest
                or latest[-1][0] != result["seq"]
                or store.load(project).version != p.version
            ):
                return dict(
                    action="keep", reason="学习状态已变化，本次建议未应用。", status="unapplied"
                )
            if store.get_active_interaction(project):
                return dict(
                    action="keep", reason="当前互动尚未结束，不变更顺序。", status="unapplied"
                )
            return apply_decision(
                store,
                project,
                decision or candidate,
                p.version,
                "bank-" + str(result["seq"]),
                authority="personal_agent_v1" if decision else "local_math_policy_v1",
                audit=audit,
            )
    except Exception as exc:
        log.warning("Skipping unavailable local plan (%s)", type(exc).__name__)
        return dict(action="keep", reason="作答已保存，计划未更新，请刷新查看。")


def adapt_draft(modules):
    """Local-only cold start: bring a prerequisite-free review earlier in an unconfirmed draft."""
    user = get_current_user_or_none()
    if not user or not modules:
        return modules
    try:
        if not bank.postgres_accounts.enabled():
            return modules
        with bank.postgres_accounts.connect_raw() as c:
            if not c.execute("select to_regclass('math_profiles')").fetchone()[0]:
                return modules
            row = c.execute(
                "select digest, p.body->'snapshots' from math_profiles p join math_catalog using(batch) where owner=%s and batch=%s",
                (user.id, bank.BATCH),
            ).fetchone()
        if not row:
            return modules
        nodes, children, *_ = bank.resources(row[0])
        history = {i: v for s in row[1] for i, v in enumerate(s["vector"]) if v > 0}
        draft = [m.model_copy(deep=True) for m in modules]
        for m in draft:
            for j, k in enumerate(m.knowledge_points):
                if k.prerequisite_ids:
                    continue
                matched = bank.targets([k.name], nodes, children)
                if len(matched) == 1 and history.get(nodes[next(iter(matched))]["k"], 1) < 0.5:
                    m.knowledge_points.insert(0, m.knowledge_points.pop(j))
                    break
        return draft
    except Exception as exc:
        log.warning("Using unchanged draft (%s)", type(exc).__name__)
        return modules
