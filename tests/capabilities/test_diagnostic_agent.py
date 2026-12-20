"""Only simulated model responses are used, including in account isolation tests."""

import asyncio
from contextlib import nullcontext
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from deeptutor.learning import diagnostic_agent as agent
from deeptutor.learning import math_teaching, training_jobs
from deeptutor.learning.storage import LearningStore
from deeptutor.multi_user import personal_api_models
from deeptutor.services.llm import factory
from tests.capabilities.test_math_teaching import course, trials

SECRET = "DO-NOT-SEND-PRIVATE-TEXT"
ANSWER = dict(action="keep", basis="verify", teaching="retry")


@pytest.fixture
def system(tmp_path, monkeypatch):
    store = LearningStore(tmp_path)
    p = course()
    p.goal_contract.summary = SECRET
    p.name = SECRET
    p.goal_contract.time_budget = SECRET
    p.modules[0].name = SECRET
    p.modules[0].knowledge_points[0].name = SECRET
    store.save(p)
    p = store.load("math")
    user = SimpleNamespace(
        id="test-private", scope=SimpleNamespace(kind="user", user_id="test-private")
    )
    monkeypatch.setattr(agent, "get_current_user_or_none", lambda: user)
    monkeypatch.setattr(math_teaching, "get_current_user_or_none", lambda: user)
    monkeypatch.setattr(
        personal_api_models,
        "profiles",
        lambda: [dict(binding="deepseek", api_key=SECRET, models=[dict(model="my-model")])],
    )
    call = AsyncMock(return_value=json.dumps(ANSWER))
    monkeypatch.setattr(factory, "complete_with_config", call)
    monkeypatch.setattr(
        "deeptutor.learning.personal_training.active_parameters", lambda *args: None
    )
    return store, p, call


def practice(system, monkeypatch, enabled=True):
    store, p, call = system
    events = list(enumerate(trials(p), 1))
    for _, r in events:
        r.update(
            ks=[1],
            grade="七年级",
            surface="tutor",
            recommendation=dict(name=r["primary"], text=SECRET, difficulty=1),
            answer=SECRET,
            key=SECRET,
            signals={"history_p": 0.42, "raw": SECRET},
            akt=0.31,
            bkt=0.25,
        )
    db = SimpleNamespace(execute=lambda *args: SimpleNamespace(fetchall=lambda: events))
    monkeypatch.setattr(
        math_teaching.bank.postgres_accounts, "connect_raw", lambda: nullcontext(db)
    )
    return math_teaching.after_answer(
        store, "math", dict(project_revision=p.version, seq=2), enabled
    )


def test_math_keep_overrides_rule_and_audits_fields(system, monkeypatch):
    store, p, call = system
    result = practice(system, monkeypatch)
    assert result["action"] == "keep" and result["status"] == "applied", result
    assert store.load("math").modules == p.modules
    config = call.call_args.args[0]
    assert config.api_key == SECRET and config.effective_url == "https://api.deepseek.com"
    payload = call.call_args.kwargs["prompt"]
    assert SECRET not in payload and "test-private" not in payload
    body = json.loads(payload)
    assert body["math"]["akt"]["history_p"] == 0.42 and body["can_reorder"]
    audit = agent.status(store, "math")["history"]
    assert len(audit) == 1 and audit[0]["fields"] == sorted(agent.fields(body))
    assert SECRET not in json.dumps(audit)
    assert (
        agent.advice(store, store.load("math"), p.modules[0].knowledge_points[2])
        == agent.ACTIONS["retry"]
    )


def test_training_maps_ordinals_and_is_idempotent(system):
    store, p, call = system
    call.return_value = json.dumps(
        dict(ANSWER, action="reorder", module_order=["m0"], point_order={"m0": ["k0", "k2", "k1"]})
    )
    run = {"id": SECRET, "n": 32, "validation_metrics": {"n": 12, "text": SECRET}}
    for _ in range(2):
        result = asyncio.run(training_jobs.plan(store, "math", run, "job"))
        assert result["action"] == "reorder", result
    assert call.await_count == 1
    assert SECRET not in call.call_args.kwargs["prompt"]
    assert [k.id for k in store.load("math").modules[0].knowledge_points] == ["0", "2", "1"]


@pytest.mark.parametrize(
    "order", [["k2", "k1", "k0"], ["k0", "k0", "k1"], ["k0", "k1", "k2"], ["k0", "k1", "unknown"]]
)
def test_training_rejects_wrong_orders(system, order):
    store, p, call = system
    call.return_value = json.dumps(
        dict(ANSWER, action="reorder", module_order=["m0"], point_order={"m0": order})
    )
    result = asyncio.run(training_jobs.plan(store, "math", {}, "job"))
    assert result["action"] == "keep"
    assert store.load("math").modules == p.modules


@pytest.mark.parametrize("reason", ["timeout", "malformed", "forbidden", "extra"])
def test_no_free_text_or_unapproved_action(system, monkeypatch, reason):
    store, p, call = system
    if reason == "timeout":
        call.side_effect = TimeoutError(SECRET)
    else:
        call.return_value = {
            "malformed": SECRET,
            "forbidden": json.dumps(dict(ANSWER, teaching="fade_one_step")),
            "extra": json.dumps(dict(ANSWER, comment=SECRET)),
        }[reason]
    result = practice(system, monkeypatch)
    assert result["action"] == "reorder" and result["status"] != "applied"
    assert SECRET not in json.dumps(agent.status(store, "math")["history"])
    assert store.load("math").support_plans == {}


def test_opt_out_survives_reload(system, monkeypatch):
    store, p, call = system
    new = agent.preference(store, "math", False, p.version)
    assert not new["enabled"]
    with pytest.raises(ValueError):
        agent.preference(store, "math", True, p.version)
    updated = store.load("math")
    assert practice((store, updated, call), monkeypatch)["status"] == "disabled"
    asyncio.run(training_jobs.plan(store, "math", {}, "job"))
    call.assert_not_called()


def test_stale_reply_never_applied(system, monkeypatch):
    store, p, call = system

    async def changed(*args, **kwargs):
        agent.preference(store, "math", False, p.version)
        return json.dumps(dict(ANSWER, action="reorder"))

    call.side_effect = changed
    assert practice(system, monkeypatch)["status"] == "unapplied"
    assert agent.status(store, "math")["history"][0]["status"] == "unapplied"
    assert store.load("math").modules == p.modules


def test_no_personal_provider_no_fallback_to_server(system, monkeypatch):
    store, p, call = system
    monkeypatch.setattr(personal_api_models, "profiles", lambda: [])
    assert practice(system, monkeypatch)["status"] == "unconfigured"
    assert not agent.status(store, "math")["history"][0]["fields"]
    call.assert_not_called()


def test_skip_on_disabled_or_unauthenticated(system, monkeypatch):
    _, _, call = system
    assert practice(system, monkeypatch, False)["action"] == "keep"
    monkeypatch.setattr(agent, "get_current_user_or_none", lambda: None)
    assert practice(system, monkeypatch)["status"] == "unconfigured"
    call.assert_not_called()


def test_native_help_and_strategy_are_only_counts(system):
    from deeptutor.learning.diagnosis import assessment_context
    from deeptutor.learning.diagnostic_summary import summary
    from deeptutor.learning.models import LearningEvidence, PendingQuestion
    from deeptutor.learning.strategy_effects import PROTOCOL

    store, p, _ = system
    kp = p.modules[0].knowledge_points[0]
    for i in range(3):
        q = PendingQuestion(
            question_id=f"task{i}",
            knowledge_point_id=kp.id,
            prompt=SECRET + str(i),
            question_type="short",
            expected_answer=SECRET,
            goal_version=1,
        )
        ctx = assessment_context(p, q, SECRET, "short", scaffold_level=2 if i == 2 else 0)
        p.learning_evidence.append(
            LearningEvidence(
                evidence_id=f"e{i}",
                question_id=q.question_id,
                knowledge_point_id=kp.id,
                diagnostic_context=ctx,
                evidence_kind="application",
                result="correct",
                timestamp=10 + i,
                session_id=SECRET + str(i),
                turn_id=SECRET + "-turn-" + str(i),
                learner_answer=SECRET,
            )
        )
    p.evolution = {
        "consent": True,
        "protocol": PROTOCOL,
        "exposures": [
            dict(
                id=SECRET,
                at=5,
                objective_id=kp.id,
                version="baseline",
                goal_version=1,
                objective_scope=ctx.objective_scope,
                question_id=SECRET,
                task_version=SECRET,
                quote=SECRET,
            )
        ],
    }
    body = summary(p, kp, store)
    assert SECRET not in json.dumps(body)
    assert body["recent_native"]["independent"]["correct"] == 2
    assert body["recent_native"]["assisted"]["correct"] == 1
    assert body["bkt"]["n"] == 2
    assert body["support"]["latest_delivered_level"] == 2
    assert body["support"]["spaced_independent_successes"]
    assert body["rsi_observational"]["active"]["immediate"]["correct"] == 1
    for receipt in p.learning_evidence:
        receipt.turn_id = ""
    assert summary(p, kp, store)["rsi_observational"]["active"]["immediate"]["n"] == 0
    p.evolution["consent"] = False
    assert summary(p, kp, store)["rsi_observational"] is None


def test_model_cannot_override_independent_mode(system, monkeypatch):
    store, p, call = system
    p.support_plans["2"] = {"mode": "independent", "level": 0}
    store.save(p)
    call.return_value = json.dumps(dict(ANSWER, teaching="hint"))
    outcome = practice((store, store.load("math"), call), monkeypatch)
    assert outcome["status"] == "invalid"
    assert store.load("math").support_plans == p.support_plans


def test_unmeasured_history_stays_unknown():
    from deeptutor.learning.diagnostic_summary import bank_signals

    resources = ({"1": {"k": 0}, "2": {"k": 1}}, {}, {"1": ["2"]}, {})
    profile = {"snapshots": [{"date": "2024-12-01", "vector": [0, 0]}]}
    s = bank_signals(profile, resources, 0, [], False)
    assert s["history_p"] is None and s["history_n"] == 0
    assert s["unmeasured"] == 1 and s["historical_low"] == 0
