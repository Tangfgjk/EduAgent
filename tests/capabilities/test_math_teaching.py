from datetime import date

from deeptutor.learning.goal_models import GoalContract
from deeptutor.learning.math_teaching import choose, guidance, scope_key
from deeptutor.learning.models import KnowledgePoint, LearningModule, LearningProgress
from deeptutor.learning.plan_versions import history, rollback
from deeptutor.learning.storage import LearningStore
from deeptutor.learning.training_jobs import apply_decision


def course():
    ks = [
        KnowledgePoint(id=str(i), name=n, type="concept", module_id="m")
        for i, n in enumerate(["数轴", "有理数", "一元一次方程"])
    ]
    return LearningProgress(
        book_id="math",
        name="数学",
        data_origin="learner",
        wenjin_enabled=True,
        current_module_id="m",
        current_kp_index=0,
        goal_contract=GoalContract(
            version=1,
            assessment_version=1,
            level="understand",
            summary="理解",
            confirmed_at=1,
            evidence_since=1,
        ),
        modules=[LearningModule(id="m", name="数学", order=0, knowledge_points=ks)],
    )


def trials(p):
    k = p.modules[0].knowledge_points[-1]
    return [
        dict(
            objective=k.id,
            objective_scope=scope_key(k),
            goal_version=1,
            score=0,
            primary="方程定义",
            pid=i,
            date=str(date.today()),
        )
        for i in [2, 3]
    ]


def test_plan_rolls_back_without_changing_evidence(tmp_path):
    store = LearningStore(tmp_path)
    p = course()
    store.save(p)
    p = store.load("math")
    decision = choose(p, trials(p))
    assert decision.action == "reorder"
    apply_decision(store, "math", decision, p.version, "bank-1", authority="local_math_policy_v1")
    changed = store.load("math")
    assert [k.id for k in changed.modules[0].knowledge_points] == ["0", "2", "1"]
    rollback(store, "math", history(store, "math")[0]["id"], changed.version)
    assert store.load("math").modules == p.modules
    assert not store.load("math").learning_evidence


def test_never_reorder_from_scores_alone():
    p = course()
    logs = trials(p)
    for r in logs:
        r.update(akt=0, bkt=0)
    assert choose(p, logs[:1]).action == "keep"
    assert choose(p, [logs[0], logs[0]]).action == "keep"
    assert choose(p, [logs[0], dict(logs[1], score=1)]).action == "keep"
    p.modules[0].knowledge_points[-1].prerequisite_ids = ["1"]
    assert choose(p, trials(p)).action == "keep"
    p.goal_needs_confirmation = True
    assert choose(p, logs).action == "keep"


def test_context_does_not_treat_bank_as_native_or_overwrite_choice():
    p = course()
    logs = trials(p)
    g = guidance(p, logs, "2", "classroom")
    assert g["bank_count"] == 2 and g["native_count"] == 0 and g["review"]
    assert "回看" in g["suggestion"]
    assert "反例" in guidance(p, logs, "2", "teach_ai")["suggestion"]
    p.support_plans["2"] = {"mode": "independent"}
    assert "独立" in guidance(p, logs, "2", "tutor")["suggestion"]
    p.modules[0].knowledge_points[-1].name = "新任务"
    assert not guidance(p, logs, "2", "tutor")["review"]


def test_mixed_skill_and_stale_goal_do_not_reorder():
    p = course()
    a, b = trials(p)
    assert choose(p, [a, dict(b, primary="其他")]).action == "keep"
    assert choose(p, [a, dict(b, recommendation={"name": "其他"})]).action == "keep"
    assert choose(p, [a, dict(b, goal_version=2)]).action == "keep"
    assert choose(p, [a, dict(b, objective_scope="stale")]).action == "keep"


def test_delayed_review_is_advisory():
    from datetime import timedelta

    p = course()
    r = dict(trials(p)[0], score=1)
    assert not guidance(p, [r], "2", "tutor")["review"]
    r["date"] = (date.today() - timedelta(days=3)).isoformat()
    assert guidance(p, [r], "2", "tutor")["review"][0]["id"] == "2"
    assert not p.learning_evidence and not p.review_queue


def test_roll_back_blocks_automatic_reapplication(tmp_path, monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace

    from deeptutor.learning import math_teaching as mt

    store = LearningStore(tmp_path)
    store.save(course())
    p = store.load("math")
    events = list(enumerate(trials(p), 1))
    db = SimpleNamespace(execute=lambda *args: SimpleNamespace(fetchall=lambda: events))
    monkeypatch.setattr(mt.bank.postgres_accounts, "connect_raw", lambda: nullcontext(db))
    monkeypatch.setattr(mt, "get_current_user_or_none", lambda: SimpleNamespace(id="sample"))

    def run(version, seq=2, enabled=True):
        return mt.after_answer(store, "math", dict(project_revision=version, seq=seq), enabled)

    assert run(p.version, enabled=False)["action"] == "keep"
    assert run(p.version, 1)["action"] == "keep"
    assert run(p.version)["action"] == "reorder"
    rollback(store, "math", history(store, "math")[0]["id"], store.load("math").version)
    events.append((3, dict(events[-1][1], pid=33)))
    assert run(store.load("math").version, 3)["action"] == "keep"
    assert store.load("math").modules == p.modules
