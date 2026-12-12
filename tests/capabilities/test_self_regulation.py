"""Process reports remain durable, source-backed and separate from mastery."""

import copy

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from deeptutor.learning import self_regulation as process
from deeptutor.learning.models import KnowledgePoint, LearningModule, LearningProgress
from deeptutor.learning.project_continuity import project_handoff
from deeptutor.learning.storage import LearningStore


@pytest.fixture
def store(tmp_path):
    st = LearningStore(tmp_path / "learning")
    st.save(
        LearningProgress(
            book_id="p",
            wenjin_enabled=True,
            modules=[
                LearningModule(
                    id="m",
                    name="Module",
                    order=0,
                    knowledge_points=[
                        KnowledgePoint(id="k", name="Skill", type="memory", module_id="m")
                    ],
                )
            ],
        )
    )
    return st


def record(st, **kwargs):
    return process.record(
        st,
        "p",
        st.load("p").version,
        "review-request-1",
        "reflect",
        "我需要先检查自己能否解释",
        "请求一个例子后再独立核查",
        **kwargs,
    )


def test_unknown_process_has_no_scores_or_personality_inference(store):
    value = process.load(store, "p")
    assert all(c["status"] == "unknown" and c["count"] == 0 for c in value["categories"])
    assert "score" not in value and "mastery" not in value


def test_durable_report_handoff_never_changes_mastery_or_training_labels(store):
    before = copy.deepcopy(store.load("p"))
    record(store, objective_id="k")
    reloaded = LearningStore(store.db_path.parent)
    p = reloaded.load("p")
    assert len(p.process_notes) == 1
    assert p.learning_evidence == before.learning_evidence
    assert p.quiz_attempts == before.quiz_attempts
    assert p.mastery_levels == before.mastery_levels
    assert p.goal_contract == before.goal_contract
    packet = project_handoff(p, reloaded)
    assert packet["learning_process"]["recent_notes"][0]["next_step"] == "请求一个例子后再独立核查"
    assert packet["learning_process"]["actions"][2]["recent"][0]["basis"] == "learner_self_report"


def test_retry_does_not_duplicate_and_stale_new_submission_preserves_current_state(store):
    revision = store.load("p").version
    record(store)
    args = (
        store,
        "p",
        revision,
        "review-request-1",
        "reflect",
        "我需要先检查自己能否解释",
        "请求一个例子后再独立核查",
    )
    process.record(*args)
    assert len(store.load("p").process_notes) == 1
    with pytest.raises(ValueError):
        process.record(store, "p", revision, "review-request-1", "reflect", "另一个内容")
    with pytest.raises(RuntimeError):
        process.record(store, "p", revision, "another-request", "adjust", "修改方法")
    assert len(store.load("p").process_notes) == 1


def test_help_is_positive_process_fact_with_original_turn_and_not_teacher_decision(store):
    def actions(tx):
        tx.emit(
            "scaffold.requested", {"kind": "hint", "objective_id": "k"}, session_id="s", turn_id="t"
        )
        tx.emit("support.plan_changed", {"authority": "tutor_model", "reason": "模型自行减少帮助"})

    store.mutate("p", actions)
    categories = {c["id"]: c for c in process.load(store, "p")["categories"]}
    item = categories["help_seeking"]["recent"][0]
    assert item["session_id"] == "s" and item["turn_id"] == "t"
    assert item["basis"] == "observed_action" and item["text"] == "请求一个提示"
    assert categories["adjustment"]["count"] == 0
    assert store.load("p").learning_evidence == []


def test_api_validates_authority_objective_and_revision(store, monkeypatch):
    from deeptutor.api.routers import mastery_path

    monkeypatch.setattr(mastery_path, "LearningStore", lambda: store)
    app = FastAPI()
    app.include_router(mastery_path.router, prefix="/api/mastery-paths")
    client = TestClient(app)
    url = "/api/mastery-paths/topics/p/learning-process"
    body = dict(
        source_revision=store.load("p").version,
        request_id="new-review-123",
        kind="monitor",
        text="还需要检查",
        objective_id="k",
    )
    assert client.post(url, json={**body, "authority": "tutor_model"}).status_code == 422
    assert client.post(url, json={**body, "text": "   "}).status_code == 422
    assert client.post(url, json={**body, "objective_id": "foreign"}).status_code == 422
    assert client.post(url, json=body).status_code == 200
    assert client.post(url, json=body).status_code == 200
    assert client.post(url, json={**body, "request_id": "stale-review-123"}).status_code == 409
    assert client.get(url).json()["categories"][2]["count"] == 1


def test_postgres_roundtrip_keeps_source_sqlite_unchanged(store):
    from pathlib import Path
    from unittest.mock import patch

    from psycopg import sql

    from deeptutor.services.storage.postgres_adapter import connect_raw, schema_name
    from deeptutor.services.storage.postgres_migration import migrate

    migrate(store.db_path)
    try:
        with patch(
            "deeptutor.services.storage.postgres_adapter.enabled",
            side_effect=lambda p: Path(p).resolve() == store.db_path.resolve(),
        ):
            record(store)
            assert len(LearningStore(store.db_path.parent).load("p").process_notes) == 1
            assert len(process.load(store, "p")["recent_notes"]) == 1
        assert store.load("p").process_notes == []
    finally:
        with connect_raw() as c:
            c.execute(
                sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema_name(store.db_path)))
            )


def test_process_read_retries_until_revision_matches(store, monkeypatch):
    original = store.load
    reads = []

    def concurrent_read(project):
        value = original(project)
        reads.append(project)
        if len(reads) == 2:
            value.version += 1
        return value

    monkeypatch.setattr(store, "load", concurrent_read)
    assert process.load(store, "p")["source_revision"] == original("p").version
    assert len(reads) == 4
