"""Closed projection for personal teaching decisions. No learner-authored text."""

from datetime import date
import math
import re
import time

from deeptutor.learning.goal_contract import active, assessment_version
from deeptutor.learning.strategy_effects import PROTOCOL, episodes, experiment_rows
from deeptutor.learning.wenjin import KINDS, objective_evidence


def number(value):
    if type(value) in (int, float) and math.isfinite(value):
        return round(value, 4)
    return None


def bank_signals(profile, res, skill, following, due):
    """Reduce locally while the account's historical snapshots are in memory."""
    nodes, _, pre, items, *_ = res
    idx = next(i for i, n in nodes.items() if n["k"] == skill)
    prior = [
        (s["date"], s["vector"][skill]) for s in profile["snapshots"] if s["vector"][skill] > 0
    ]
    deps = {nodes[i]["k"] for i in pre.get(idx, ())} - {None}
    tested = {k: s["vector"][k] for s in profile["snapshots"] for k in deps if s["vector"][k] > 0}
    age = (date.today() - date.fromisoformat(prior[-1][0])).days if prior else None
    return dict(
        history_p=number(prior[-1][1]) if prior else None,
        history_age_months=max(0, age // 30) if age is not None else None,
        history_n=len(prior),
        history_delta=number(prior[-1][1] - prior[-2][1]) if len(prior) > 1 else None,
        prerequisites=len(deps),
        historical_low=sum(x < 0.5 for x in tested.values()),
        unmeasured=len(deps) - len(tested),
        candidates=len(following),
        next_same_skill=bool(following and items[following[0]["pid"]]["ks"][0] == skill),
        next_difficulty=following[0]["difficulty"] if following else None,
        due=bool(due),
    )


def math_summary(last, logs):
    s = last.get("signals", {})
    recent = [
        r for r in logs if r["objective"] == last["objective"] and r["ks"][0] == last["ks"][0]
    ][-6:]
    return {
        "subject": "math",
        "grade": {"七年级": 7, "八年级": 8, "九年级": 9}.get(last["grade"]),
        "surface": last["surface"]
        if last["surface"] in ("classroom", "teach_ai", "diagnosis", "tutor")
        else None,
        "akt": {
            "calibrated": False,
            "before": number(last.get("akt")),
            "next_candidate": number(last.get("next_akt")),
            "next_same_skill": s.get("next_same_skill") is True,
            **{
                k: number(s.get(k))
                for k in ("history_p", "history_age_months", "history_n", "history_delta")
            },
        },
        "bank_bkt_default": number(last.get("bkt")),
        "recent_bank": {
            "help": "unknown",
            "n": len(recent),
            "correct": sum(r["score"] == 1 for r in recent),
            "last_correct": last["score"] == 1,
            "trailing_errors": next(
                (i for i, r in enumerate(reversed(recent)) if r["score"]), len(recent)
            ),
        },
        "graph": {k: number(s.get(k)) for k in ("prerequisites", "historical_low", "unmeasured")},
        "practice": {
            "difficulty": number(last["recommendation"]["difficulty"]),
            "primary_matches_target": last["primary"] == last["recommendation"]["name"],
            "due": s.get("due") is True,
            "candidates": number(s.get("candidates")),
            "next_difficulty": number(s.get("next_difficulty")),
        },
    }


def rsi_summary(p, kp):
    from deeptutor.learning.evolution import TEMPLATES
    from deeptutor.learning.math_teaching import scope_key

    state = p.evolution
    if not state.get("consent") or state.get("protocol") != PROTOCOL:
        return None
    history = [
        e
        for e in episodes(p)
        if e["objective_id"] == kp.id
        and e["objective_scope"] == scope_key(kp)
        and e.get("goal_version", 0) == assessment_version(p)
    ]
    result = {}
    for key in ("active", "candidate"):
        arm = state.get(key) or (
            {"version": "baseline", "template": "reason_first"} if key == "active" else None
        )
        if not arm:
            continue
        candidate = state.get("candidate") or {}
        if key == "candidate" and candidate.get("status") != "trial":
            continue
        rows = [e for e in history if e["version"] == arm["version"]]
        if candidate.get("status") == "trial":
            rows = [e for e in rows if e["at"] >= candidate["created_at"]]
        template = arm.get("template")
        data = {"delivered": len(rows), "style": template if template in TEMPLATES else None}
        for slot in ("immediate", "delayed"):
            outcomes = [e[slot] for e in rows if e[slot]]
            data[slot] = {
                "n": len(outcomes),
                "correct": sum(o.result == "correct" for o in outcomes),
            }
        result[key] = data
    return result


def point_summary(p, kp, store):
    from deeptutor.learning.bkt import diagnostic_estimate
    from deeptutor.learning.check_cycles import state_for
    from deeptutor.learning.learning_support import support_plan

    evidence = objective_evidence(p, kp)
    bkt = diagnostic_estimate(p, kp, store=store)
    support = support_plan(p, kp.id)
    cycle = state_for(p, kp)
    recent = [o for o in experiment_rows(p) if o.objective_id == kp.id][-8:]
    sources = {}
    successes = [o for o in recent if o.assistance == "independent" and o.result == "correct"]
    spaced = len({o.session_id for o in successes if o.session_id}) >= 2 or bool(
        successes and successes[-1].occurred_at - successes[0].occurred_at >= 86400
    )
    for mode in ("independent", "assisted", "unknown"):
        group = [o for o in recent if o.assistance == mode]
        sources[mode] = dict(
            n=len(group),
            correct=sum(o.result == "correct" for o in group),
            deterministic=sum(o.context.grading_method == "deterministic" for o in group),
        )
    return {
        "evidence": {
            k: evidence[k]
            for k in (
                "goal_achieved",
                "distinct_tasks",
                "missing",
                "confidence",
                "model_feedback_used",
            )
        },
        "recent_native": sources,
        "recent_native_errors": sum(o.result == "incorrect" for o in recent),
        "recent_native_partial": sum(o.result == "partial" for o in recent),
        "bkt": {
            "source": bkt["parameter_origin"],
            "n": bkt["n_eligible"],
            "streams": [
                dict(
                    ability=s["ability"] if s["ability"] in KINDS else None,
                    n=s["n_eligible"],
                    known=number(s["p_known"]),
                    correct_next=number(s["p_correct_next"]),
                    semantic=s["semantic_grading_unvalidated"],
                )
                for s in bkt["streams"][:8]
            ],
        },
        "support": {
            "level": number(support["level"]),
            "mode": support["mode"]
            if support["mode"] in ("adaptive", "independent", "more_support")
            else None,
            "invalidated": support["evidence_invalidated"],
            "latest_delivered_level": recent[-1].context.scaffold_level if recent else None,
            "spaced_independent_successes": spaced,
            "distinct_independent_successes": len({o.context.task_version for o in successes}),
            "changes_allowed": False,
        },
        "review": {
            "phase": cycle["phase"],
            "status": cycle["status"],
            "completed": cycle["completed_cycles"],
            "due": any(
                q.knowledge_point_id == kp.id and q.due_at <= time.time() for q in p.review_queue
            ),
        },
        "rsi_observational": rsi_summary(p, kp),
    }


def summary(p, kp, store):
    goal = active(p)
    minutes = re.fullmatch(r"\s*(\d{1,3})\s*(?:分钟|min)\s*", goal.time_budget) if goal else None
    profile = p.learner_profile
    return {
        "goal": {
            "confirmed": bool(goal),
            "level": goal.level if goal else None,
            "minutes": int(minutes[1]) if minutes else None,
            "stage": p.current_stage.value,
            "type": kp.type.value,
            "strategy": profile.teaching_strategy if profile else None,
        },
        **point_summary(p, kp, store),
    }


def training_summary(p, run):
    """One-time ordinals have no stable relationship with database keys."""
    points = [k for m in p.modules for k in m.knowledge_points]
    names = {k.id: f"k{i}" for i, k in enumerate(points)}
    modules = {m.id: f"m{i}" for i, m in enumerate(p.modules)}
    facts = experiment_rows(p)
    outline = {}
    for m in p.modules:
        outline[modules[m.id]] = []
        for k in m.knowledge_points:
            ev = objective_evidence(p, k, observations=facts)
            outline[modules[m.id]].append(
                dict(
                    point=names[k.id],
                    kind=k.type.value,
                    requires=[names[d] for d in k.prerequisite_ids if d in names],
                    attempts=ev["attempts"],
                    independent_successes=ev["independent_successes"],
                    verified=ev["goal_achieved"],
                    missing=ev["missing"],
                )
            )
    fit = {
        "activated": run.get("activated") is True,
        "n": number(run.get("n")),
        "sequences": number(run.get("sequences")),
    }
    for key in ("baseline_metrics", "validation_metrics"):
        fit[key] = {k: number(run.get(key, {}).get(k)) for k in ("n", "brier", "log_loss")}
    return {"outline": outline, "personal_bkt_fit": fit}, modules, names
