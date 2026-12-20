"""Versioned personal teaching skills, using sealed host teaching actions only."""

import time
from typing import Literal
import uuid

from pydantic import Field, StrictInt

from deeptutor.learning.inquiry_models import StrictModel
from deeptutor.learning.longitudinal import digest, valid_rows


class SkillSpec(StrictModel):
    name: str = Field(min_length=2, max_length=80)
    template: Literal[
        "reason_first", "contrast_first", "self_explain", "plan_first", "boundary_check"
    ]
    family: Literal[
        "concept", "procedure", "strategy", "metacognition", "evidence", "participation"
    ] = "strategy"
    representation: Literal["plain", "visual", "symbolic", "everyday"] = "plain"
    pacing: Literal["one_step", "brief_overview"] = "one_step"
    hypothesis: str = Field(min_length=8, max_length=600)
    applicability: str = Field(min_length=4, max_length=400)


class SkillCommand(StrictModel):
    action: Literal["save", "archive", "try", "evaluate"]
    source_revision: StrictInt = Field(ge=0)
    request_id: str = Field(min_length=8, max_length=120)
    skill_id: str = Field(default="", max_length=100)
    skill_version: StrictInt = Field(default=0, ge=0)
    source_project: str = Field(default="", max_length=200)
    spec: SkillSpec | None = None
    observation_ids: list[str] = Field(default_factory=list, max_length=10)


REPRESENTATIONS = {
    "plain": "Use concise plain-language reasoning.",
    "visual": "Use a small textual sketch or visual analogy only when useful; clarify its limits.",
    "symbolic": "Connect symbols to meaning and state relevant conditions.",
    "everyday": "Use a clearly marked everyday example and explain its relation to the concept.",
}
PACINGS = {
    "one_step": "Offer one small learning step, then wait.",
    "brief_overview": "Give a brief overview, ask one question, then wait.",
}


def admission(policy):
    from deeptutor.learning.evolution import regression_check

    result = regression_check(policy.get("template", ""))
    if not policy.get("skill_spec"):
        return result
    try:
        spec = SkillSpec.model_validate(policy["skill_spec"])
    except ValueError:
        return {**result, "passed": False, "skill_digest": "invalid"}
    result["skill_digest"] = digest(spec.model_dump(mode="json"))
    result["passed"] = bool(
        result["passed"]
        and spec.template == policy["template"]
        and result["skill_digest"] == policy.get("skill_digest")
    )
    result["scope"] = "sealed_action_and_bounded_presentation"
    return result


def context_valid(progress, policy):
    from deeptutor.learning.goal_contract import assessment_version

    contract = policy.get("evaluation_contract")
    if not contract:
        return policy.get("version", "baseline") == "baseline" or progress.material_revision == 0
    if contract.get("material_revision", 0) != progress.material_revision:
        return False
    from deeptutor.learning.diagnosis import _digest

    return contract.get("goal_version") == assessment_version(progress) and contract.get(
        "objective_scopes"
    ) == {
        k.id: _digest(k.model_dump(mode="json"))
        for m in progress.modules
        for k in m.knowledge_points
    }


def eligible(progress, policy):
    check = admission(policy)
    if not check["passed"] or not context_valid(progress, policy):
        return False
    if policy.get("version", "baseline") == "baseline":
        return True
    saved = policy.get("regression", {})
    return bool(
        saved.get("passed")
        and all(
            saved.get(key) == check.get(key)
            for key in ("constraint_hash", "template_hash", "skill_digest")
        )
    )


def instruction(policy):
    if not policy.get("skill_spec"):
        return ""
    spec = SkillSpec.model_validate(policy["skill_spec"])
    # No editable name, hypothesis or applicability is concatenated as policy.
    return REPRESENTATIONS[spec.representation] + " " + PACINGS[spec.pacing]


def selected(progress, key, version=0):
    skill = progress.teaching_skills.get(key)
    if not skill:
        raise LookupError("教学技能不存在")
    revisions = skill["revisions"]
    item = next((r for r in revisions if r["version"] == (version or len(revisions))), None)
    if item is None:
        raise LookupError("技能版本不存在")
    return skill, item


def audit(progress, *, now=None):
    """Append a version-bound decision when its effective evidence basis changes."""
    state = progress.evolution
    if not state.get("consent"):
        return
    from copy import deepcopy

    evaluation = deepcopy(state.get("evaluation", {}))
    candidate = state.get("candidate") or {}
    valid = valid_rows(progress)
    key = digest(
        [
            progress.material_revision,
            state.get("status"),
            state.get("active"),
            candidate,
            evaluation,
            [r.observation_id for r in valid],
        ]
    )
    history = state.setdefault("audits", [])
    if history and history[-1]["digest"] == key:
        return
    from deeptutor.learning.goal_contract import assessment_version

    history.append(
        dict(
            id=uuid.uuid4().hex,
            digest=key,
            at=now or time.time(),
            goal_version=assessment_version(progress),
            material_revision=progress.material_revision,
            candidate_version=candidate.get("version", ""),
            skill_digest=candidate.get("skill_digest", ""),
            status=state.get("status", "collecting_evidence"),
            active_version=state.get("active", {}).get("version", "baseline"),
            reason=decision_reason(state),
            evidence_digest=digest([r.model_dump(mode="json") for r in valid]),
            evaluation=evaluation,
        )
    )
    if len(history) > 80:
        del history[1]
        state["compacted_audits"] = state.get("compacted_audits", 0) + 1


def decision_reason(state):
    if not state.get("consent"):
        return "未开启试用，保持本人选择。"
    candidate = state.get("candidate")
    if not candidate:
        return "尚无待比较候选；积累有效表现，智能体可提出可检验假设，也可保持原方式。"
    status = state.get("status")
    if status in {"rolled_back", "rejected"}:
        if (state.get("history") or [{}])[-1].get("event") == "evaluation_scope_changed":
            return "学习目标、资料版本或大纲已变化，旧策略试用已停止。保留历史作答，按新条件重新收集可比证据。"
        return "候选不满足约束或可比效果要求；保留审查记录并恢复或保持原方式。"
    if status == "monitoring":
        return (
            "候选达到当前可比观察门槛，已可逆启用；继续观察新独立与延迟表现，不能据此宣称因果改善。"
        )
    evaluation = state.get("evaluation") or {}
    problems = []
    for arm, label in (("baseline", "原方式"), ("candidate", "候选")):
        m = evaluation.get(arm, {})
        for phase, text in (("independent", "独立后测"), ("delayed", "至少一天后的保持")):
            if not m.get(phase + "_comparable"):
                problems.append(f"{label}{text}可比证据不足")
    return (
        "；".join(problems) + "。保持原方式，不用作品评审、聊天量或受助答对补足门槛。"
        if problems
        else "可比观察仍未显示明确优势，继续观察或保持原方式。"
    )


def view(store, project):
    p = store.load(project)
    if p is None:
        raise LookupError("学习项目不存在")
    from deeptutor.learning.learning_support import strategy_view

    state = strategy_view(p)
    entries = []
    ids = store.list_all()
    for source_id in [project] + [i for i in ids[:200] if i != project]:
        source = p if source_id == project else store.load(source_id)
        if source is None:
            continue
        for skill in source.teaching_skills.values():
            if skill.get("archived") and source_id != project:
                continue
            entries.append(
                dict(
                    **skill,
                    source_project=source_id,
                    source_name=source.name,
                    local=source_id == project,
                )
            )
    return dict(
        source_revision=p.version,
        skills=entries[:100],
        skills_total=len(entries),
        skills_displayed=min(len(entries), 100),
        state=state,
        reason=decision_reason(state),
        audits=p.evolution.get("audits", [])[-20:],
        compacted_audits=p.evolution.get("compacted_audits", 0),
        projects_total=len(ids),
        projects_scanned=min(len(ids), 200),
        observation_choices=[
            dict(
                id=o.observation_id,
                objective_id=o.objective_id,
                result=o.result,
                assistance=o.assistance,
                session_id=o.session_id,
                turn_id=o.turn_id,
            )
            for o in [r for r in valid_rows(p)
                      if r.context and r.context.material_revision == p.material_revision][-20:]
        ],
        rules=[
            "资料版本变更会停止旧条件下的策略试用。保留历史记录，只比较同一版本的独立表现。",
            "技能由封闭教学动作与有界呈现选项构成，不编辑评分、权限、目标和模型权重。",
            "技能复用只复制确切版本；新项目需本人同意和自己的有效观察，重新试用。",
            "归档技能保留历史版本与已发生的交付；可停止试用、恢复旧策略。",
            "结构准入不证明教学效果；开放语义反馈和作品评分不作为自动晋升依据。",
        ],
    )


def command(store, project, body, *, actor="learner", session_id="", turn_id=""):
    body = SkillCommand.model_validate(body)
    if actor != "learner" and (
        not session_id or not turn_id or body.action not in {"save", "try", "evaluate"}
    ):
        raise ValueError("智能体操作需有效会话和轮次，不能替学生归档技能")
    if actor != "learner" and body.action == "save" and not body.observation_ids:
        raise ValueError("智能体技能草稿需引用真实观察记录")
    source = store.load(body.source_project or project)
    if source is None:
        raise LookupError("技能来源项目不存在")
    source_skill = None
    source_revision = None
    if body.action == "try":
        source_skill, source_revision = selected(source, body.skill_id, body.skill_version)
        if source_skill.get("archived"):
            raise ValueError("技能已归档，请选择有效版本")

    def change(tx):
        p = tx.progress
        state = p.evolution
        receipts = state.setdefault("library_requests", {})
        key = digest([body.model_dump(mode="json", exclude={"source_revision"}), actor])
        if body.request_id in receipts:
            if receipts[body.request_id] != key:
                raise ValueError("请求编号已用于其他操作")
            return
        if p.version != body.source_revision:
            raise RuntimeError("项目已更新，请刷新后再操作；草稿保留")
        if len(receipts) >= 400:
            raise ValueError("本项目技能操作已达上限")
        valid = {o.observation_id for o in valid_rows(p)}
        if not set(body.observation_ids) <= valid:
            raise ValueError("只能引用当前项目、当前目标的有效观察")
        if body.action == "save":
            if body.spec is None:
                raise ValueError("请填写教学技能")
            skill = p.teaching_skills.get(body.skill_id) if body.skill_id else None
            if body.skill_id and not skill:
                raise LookupError("只能修改当前项目自己的技能")
            if skill and (skill.get("archived") or len(skill["revisions"]) != body.skill_version):
                raise ValueError("技能已归档或版本已变化")
            if not skill:
                if len(p.teaching_skills) >= 30:
                    raise ValueError("本项目最多保存30个技能")
                skill = dict(id=uuid.uuid4().hex, revisions=[], archived=False)
                p.teaching_skills[skill["id"]] = skill
            if len(skill["revisions"]) >= 30:
                raise ValueError("技能版本已达上限")
            spec = body.spec.model_dump(mode="json")
            policy = dict(template=body.spec.template, skill_spec=spec, skill_digest=digest(spec))
            check = admission(policy)
            if not check["passed"]:
                raise ValueError("技能未通过封闭动作准入")
            skill["revisions"].append(
                dict(
                    version=len(skill["revisions"]) + 1,
                    spec=spec,
                    digest=policy["skill_digest"],
                    admission=check,
                    observation_ids=body.observation_ids,
                    actor=actor,
                    session_id=session_id,
                    turn_id=turn_id,
                    at=time.time(),
                )
            )
        elif body.action == "archive":
            skill, _ = selected(p, body.skill_id)
            skill["archived"] = True
        elif body.action == "try":
            if len(valid) < 6:
                raise ValueError(
                    "当前有效表现不足6条，暂时保持原方式；技能草稿已保留，继续自然学习即可，不需要刷题或故意答错。"
                )
            from deeptutor.learning.strategy_effects import propose_in_transaction

            revision = source_revision
            spec = SkillSpec.model_validate(revision["spec"])
            policy = dict(
                template=spec.template,
                skill_spec=spec.model_dump(mode="json"),
                skill_digest=revision["digest"],
                skill_ref=dict(
                    project=source.book_id, id=source_skill["id"], version=revision["version"]
                ),
            )
            propose_in_transaction(
                tx,
                spec.template,
                spec.hypothesis,
                body.observation_ids,
                session_id=session_id,
                turn_id=turn_id,
                skill=policy,
            )
        elif body.action == "evaluate":
            from deeptutor.learning.evolution import revalidate_after_repair

            revalidate_after_repair(p)
            audit(p)
        receipts[body.request_id] = key
        tx.emit(
            "strategy.library_" + body.action,
            {"request_id": body.request_id, "skill_id": body.skill_id, "authority": actor},
            session_id=session_id,
            turn_id=turn_id,
        )

    store.mutate(project, change)
    return view(store, project)
