"""Round selection, consent, forecast isolation and adaptive re-ranking."""

from contextlib import nullcontext
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from deeptutor.learning import akt_cpu, diagnostic_agent
from deeptutor.learning import math_bank as bank
from deeptutor.learning import math_strategy as strategy
from deeptutor.learning.storage import LearningStore
from deeptutor.services.llm import factory
from tests.capabilities.test_math_teaching import course

PLAN = dict(target=0, intent="practice", difficulty=1, low=65, high=85, count=2, scaffold="hint")


def catalog():
    nodes = {"1": dict(k=1, name="数轴"), "2": dict(k=2, name="有理数及其运算")}
    items = {}
    for pid in range(50):
        k = 1 if pid < 40 else 2
        items[pid] = dict(
            text=f"PRIVATE-ITEM-{pid}",
            grade="七年级",
            difficulty=1,
            ks=[k],
            nodes=[str(k)],
            fp=bank.fingerprint(f"PRIVATE-ITEM-{pid}"),
            answer="C",
            solution="PRIVATE",
        )
    return nodes, {}, {}, items, {str(i): v for i, v in items.items()}, True


def test_batch_rerank_and_failure(monkeypatch):
    seen = []

    def predict(events, candidates):
        assert events == [(1, 0, 1)]
        seen.extend(candidates)
        return [0.7 if pid == 24 else 0.01 for _, pid in candidates]

    monkeypatch.setattr(akt_cpu, "predict_candidates", predict)
    data = dict(history=[dict(ks=[1], pid=0, score=1)], snapshots=[])
    args = (["数轴"], data, [], catalog(), "七年级", [], [])
    _, picks, info = bank.select_questions(*args)
    assert picks[0]["pid"] == 24
    assert info["evaluated"] == len(seen) == len(set(seen)) == 30
    assert all(i and k == 1 for k, i in seen)
    assert all("answer" not in q and "solution" not in q for q in picks)
    monkeypatch.setattr(
        akt_cpu, "predict_candidates", lambda *_: (_ for _ in ()).throw(RuntimeError())
    )
    _, picks, info = bank.select_questions(*args)
    assert len(picks) == 5 and info["prediction_status"] == "unavailable"
    assert info["forecast"] is None
    assert not bank.select_questions(["数轴"], data, [], catalog(), "九年级", [], [])[1]


def test_bkt_and_prior_change_priority():
    data = dict(history=[], snapshots=[dict(date="2024", vector=[0, 0.4, 0.4])])
    logs = [dict(ks=[k], pid=i, score=1, bkt=b) for k, i, b in [(1, 0, 0.9), (2, 40, 0.1)]]
    m, _, _ = bank.select_questions(
        ["数轴", "有理数及其运算"], data, logs, catalog(), "七年级", [], [], prepare=True
    )
    assert m[0]["skill"] == 2
    data["snapshots"][0]["vector"] = [0, 0.01, 0.99]
    m, _, _ = bank.select_questions(
        ["数轴", "有理数及其运算"], data, logs, catalog(), "七年级", [], [], prepare=True
    )
    assert m[0]["skill"] == 1


@pytest.fixture
def session(tmp_path, monkeypatch):
    store = LearningStore(tmp_path)
    p = course()
    p.goal_contract.summary = "PRIVATE-STUDENT"
    store.save(p)
    records = []

    class DB:
        def execute(self, sql, args=()):
            if "to_regclass" in sql or "select digest" in sql:
                return SimpleNamespace(fetchone=lambda: ("digest",))
            if "select body from math_profiles" in sql:
                return SimpleNamespace(fetchone=lambda: None)
            if "select seq,submitted" in sql:
                return records
            if "select pid" in sql:
                return [(r[2]["pid"],) for r in records]
            if "insert into math_trials" in sql:
                from datetime import datetime

                records.append((len(records) + 1, datetime.now(), args[-1].obj))
                return SimpleNamespace(fetchone=lambda: (len(records),))
            assert "pg_advisory" in sql

    monkeypatch.setattr(bank.postgres_accounts, "connect_raw", lambda: nullcontext(DB()))
    monkeypatch.setattr(bank.postgres_accounts, "enabled", lambda: True)
    monkeypatch.setattr(bank, "get_current_user_or_none", lambda: SimpleNamespace(id="PRIVATE"))
    monkeypatch.setattr(bank, "current_workspace_id", lambda: "test")
    monkeypatch.setattr(bank, "resources", lambda d: catalog())
    monkeypatch.setattr(akt_cpu, "predict_candidates", lambda e, t: [0.72] * len(t))
    monkeypatch.setattr("deeptutor.learning.personal_training.active_parameters", lambda *_: None)
    monkeypatch.setattr(
        diagnostic_agent,
        "personal_config",
        lambda: SimpleNamespace(provider_name="deepseek", model="mock"),
    )
    call = AsyncMock(return_value=json.dumps(PLAN))
    monkeypatch.setattr(factory, "complete_with_config", call)
    return store, call


def select(store):
    return strategy.proposal(store, "math", "七年级", "", "diagnosis")["status"]


def test_round_flow(session):
    store, call = session
    assert bank.run(store, "math")["selection"]["prediction_status"] == "cold"
    call.assert_not_called()
    call.return_value = json.dumps(dict(PLAN, target=1))
    assert select(store) == "applied"
    payload = call.call_args.kwargs["prompt"]
    assert all(x not in payload for x in ["PRIVATE", "数轴", "有理数", "pid", "vector"])
    assert len(json.loads(payload)["targets"]) == 2
    assert diagnostic_agent.status(store, "math")["history"][0]["status"] == "applied"
    assert bank.run(store, "math", objective="0")["selection"]["mode"] == "local"
    for n in [2, 1]:
        report = bank.run(store, "math")
        info = report["selection"]
        assert info["mode"] == "agent" and info["remaining"] == n
        pid = report["questions"][0]["pid"]
        assert pid >= 40
        with pytest.raises(ValueError):
            bank.run(store, "math", pid=pid, answer="C", round_id="local")
        receipt = bank.run(store, "math", pid=pid, answer="C", round_id=info["request"])
        assert receipt["score"] == 1 and receipt["selection"] == info
        assert receipt["next_akt"] == 0.72
        with pytest.raises(ValueError):
            bank.run(store, "math", pid=pid, answer="C", round_id=info["request"])
    assert bank.run(store, "math")["selection"]["mode"] == "local"
    assert call.await_count == 1
    assert select(store) == "applied"
    payload = json.loads(call.call_args.kwargs["prompt"])
    assert any(t["recent"].get("practice", {}).get("correct") == 2 for t in payload["targets"])


@pytest.mark.parametrize(
    "change",
    [
        dict(target=7),
        dict(count=9),
        dict(low=85, high=50),
        dict(difficulty=9),
        dict(intent="transfer"),
        dict(pid=5),
    ],
)
def test_agent_cannot_select_unsupported_plan(session, change):
    store, call = session
    call.return_value = json.dumps(dict(PLAN, **change))
    assert select(store) == "invalid"
    assert bank.run(store, "math")["selection"]["mode"] == "local"


def test_consent_and_timeout(session, monkeypatch):
    store, call = session
    call.side_effect = TimeoutError()
    assert select(store) == "timeout"
    call.side_effect = None
    assert select(store) == "applied"
    diagnostic_agent.preference(store, "math", False, store.load("math").version)
    assert select(store) == "disabled"
    assert bank.run(store, "math")["selection"]["mode"] == "local"
    diagnostic_agent.preference(store, "math", True, store.load("math").version)
    monkeypatch.setattr(diagnostic_agent, "personal_config", lambda: None)
    assert select(store) == "unconfigured"
    assert bank.run(store, "math")["selection"]["mode"] == "local"
    assert call.await_count == 2
