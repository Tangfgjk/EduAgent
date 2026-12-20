"""Real PostgreSQL acceptance in disposable schemas; no student data is used."""

import asyncio
from pathlib import Path
from unittest.mock import patch
import uuid

from psycopg import sql
import pytest

from deeptutor.learning import personal_training as models
from deeptutor.learning import training_jobs as jobs
from deeptutor.learning.diagnosis import _digest
from deeptutor.learning.models import KnowledgePoint, LearningModule, LearningProgress
from deeptutor.learning.storage import LearningStore


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    original = models.connection
    schema = "acceptance_" + uuid.uuid4().hex
    try:
        with original() as c:
            c.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
    except Exception as e:
        pytest.skip("PostgreSQL unavailable: " + type(e).__name__)

    def connect():
        c = original()
        c.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(schema)))
        c.commit()
        return c

    monkeypatch.setattr(models, "connection", connect)
    monkeypatch.setattr(jobs, "connection", connect)
    store = LearningStore(tmp_path / "learning")
    points = [
        KnowledgePoint(id="k" + str(i), name="Skill " + str(i), type="memory", module_id="m")
        for i in range(2)
    ]
    store.save(
        LearningProgress(
            book_id="p",
            modules=[LearningModule(id="m", name="Module", order=0, knowledge_points=points)],
        )
    )
    rows = [
        dict(sequence_id=str(s), timestamp=i, observation_id=f"{s}-{i}", correct=int(i > 8))
        for s in range(2)
        for i in range(30)
    ]
    snapshot = {
        "id": "snapshot-test",
        "digest": "test-only",
        "rows": rows,
        "provenance": [
            {
                "observation_id": row["observation_id"],
                "objective_id": p.id,
                "eligibility": "eligible",
                "context": {"objective_scope": _digest(p.model_dump(mode="json"))},
            }
            for index, p in enumerate(points)
            for row in rows
            if row["sequence_id"] == str(index)
        ],
    }
    monkeypatch.setattr(models, "create_snapshot", lambda *args: snapshot)
    yield store, snapshot, connect
    with original() as c:
        c.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


def test_personal_model_activation_scope_and_rollback(isolated):
    store, snapshot, _ = isolated
    run = models.train(store, "p", store.load("p").version)
    assert run["status"] == "validated_candidate"
    assert run["activated"]
    point = store.load("p").modules[0].knowledge_points[0]
    result = models.active_parameters(store, "p", point.id, _digest(point.model_dump(mode="json")))
    assert result[1] == run["id"]
    assert (
        models.active_parameters(
            store, "other-project", point.id, _digest(point.model_dump(mode="json"))
        )
        is None
    )
    assert models.active_parameters(store, "p", point.id, "changed-scope") is None
    with pytest.raises(RuntimeError):
        models.rollback_parameters(store, "p", "stale-id")
    assert models.rollback_parameters(store, "p", run["id"])["restored_defaults"]
    assert (
        models.active_parameters(store, "p", point.id, _digest(point.model_dump(mode="json")))
        is None
    )
    assert models.runs(store, "p")[0]["activated"] is False


def test_learning_during_fit_preserves_previous_model(isolated, monkeypatch):
    store, _, _ = isolated
    fit = models.fit_rows

    def advance(*args):
        result = fit(*args)
        store.mutate("p", lambda tx: tx.emit("learning.changed", {}))
        return result

    monkeypatch.setattr(models, "fit_rows", advance)
    run = models.train(store, "p", store.load("p").version)
    assert run["status"] == "stale_snapshot"
    assert not models.runs(store, "p")[0]["activated"]


def test_student_job_from_receipts_to_recalculation_and_rollback(isolated, tmp_path, monkeypatch):
    """Use isolated identities, workspace roots and PG tables. No real learner records."""
    from deeptutor.learning.bkt import diagnostic_estimate
    from deeptutor.learning.diagnostic_datasets import snapshots
    from deeptutor.multi_user.models import CurrentUser, UserScope
    from deeptutor.multi_user.paths import user_context
    from tests.capabilities.test_learning_support import add, progress

    monkeypatch.setattr(
        "deeptutor.multi_user.identity.get_user_by_id", lambda uid: (uid, {"role": "student"})
    )
    student, peer = [
        CurrentUser(uid, uid, "student", UserScope("user", uid, tmp_path / uid))
        for uid in ("learner", "peer")
    ]
    with user_context(student):
        store = LearningStore()
        assert store.db_path.resolve().is_relative_to(tmp_path.resolve())
        p = progress()
        for i in range(30):
            for kind in ("application", "transfer"):
                add(p, f"{kind}-{i}", 100 + i, success=i > 8, kind=kind, session=f"s{i}")
        add(p, "help", 150, assisted=True)
        add(p, "semantic", 151, semantic=True)
        store.save(p)
        ready = models.readiness(store, "p")
        assert ready["ready"] and ready["usable_rows"] == 60 and ready["holdout_rows"] == 12
        assert ready["quality"]["excluded"] == 2
        revision = ready["source_revision"]
        job = jobs.submit(store, "p", revision)
        assert jobs.submit(store, "p", revision)["id"] == job["id"]
        snap = snapshots(store, "p", job["snapshot_id"])
        assert len(snap["rows"]) == 60 and len(snap["provenance"]) == 62
        assert all(o["session_id"] and o["turn_id"] for o in snap["provenance"])
        with pytest.raises(ValueError, match="快照"):
            models.train(store, "p", revision + 1, snap["id"])
        assert not models.runs(store, "p")

        async def complete():
            stop = asyncio.Event()
            worker = asyncio.create_task(jobs.worker(stop))
            try:
                for _ in range(150):
                    await asyncio.sleep(0.1)
                    current = jobs.list_jobs(store, "p")[0]
                    if current["status"] in {"completed", "failed"}:
                        return current
                pytest.fail("Timed out waiting for isolated student training")
            finally:
                stop.set()
                await worker

        result = asyncio.run(complete())
        assert result["id"] == job["id"] and result["status"] == "completed"
        assert result["planning"]["action"] == "keep"
        run = models.runs(store, "p")[0]
        assert run["activated"] and run["id"] == result["run_id"]
        kp = p.modules[0].knowledge_points[0]
        estimate = diagnostic_estimate(store.load("p"), kp, store=store)
        assert estimate["parameters"] == run["parameters"]
    with user_context(peer):
        other = LearningStore()
        other.save(progress())
        assert models.runs(other, "p") == [] and jobs.list_jobs(other, "p") == []
        assert not snapshots(other, "p")
        assert models.readiness(other, "p")["total_rows"] == 0
    with user_context(student):
        assert models.rollback_parameters(store, "p", run["id"])["restored_defaults"]
        restored = diagnostic_estimate(store.load("p"), kp, store=store)
        assert restored["parameters"] != estimate["parameters"]
        assert not models.train(store, "p", revision, snap["id"])["activated"]
        assert len(store.load("p").learning_evidence) == 62


def test_stale_snapshot_never_reaches_agent(monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("Stale snapshot reached planner")

    monkeypatch.setattr("deeptutor.learning.diagnostic_agent.decide", unexpected)
    stale = {"status": "stale_snapshot", "reason": "changed"}
    decision = asyncio.run(jobs.plan(None, "p", stale, "job"))
    assert decision["action"] == "keep" and decision["status"] == "unapplied"


def test_durable_worker_recovers_expired_job(isolated, monkeypatch):
    _, _, connect = isolated
    monkeypatch.setattr(
        jobs,
        "execute_job",
        lambda body, path: {
            "run_id": "test-run",
            "planning": {"action": "keep", "reason": "Test fixture"},
        },
    )
    with connect() as c:
        jobs.initialize(c)
        from psycopg.types.json import Jsonb

        c.execute(
            "INSERT INTO personal_training_jobs(id,scope,project,revision,status,lease_until,body) VALUES ('j','s','p',1,'running',0,%s)",
            (Jsonb({"id": "j", "created_at": 1}),),
        )

    async def check():
        stop = asyncio.Event()
        worker = asyncio.create_task(jobs.worker(stop))
        try:
            for _ in range(60):
                await asyncio.sleep(0.1)
                with connect() as c:
                    status = c.execute(
                        "SELECT status FROM personal_training_jobs WHERE id='j'"
                    ).fetchone()[0]
                if status == "completed":
                    break
            assert status == "completed"
        finally:
            stop.set()
            await worker

    asyncio.run(check())


def test_agent_plan_transaction_and_rollback(isolated):
    store, _, _ = isolated
    before = store.load("p")
    decision = jobs.PlanDecision(
        action="reorder",
        reason="Review recent error first",
        module_order=["m"],
        point_order={"m": ["k1", "k0"]},
    )
    result = jobs.apply_decision(store, "p", decision, before.version, "test-job")
    assert store.load("p").modules[0].knowledge_points[0].id == "k1"
    from deeptutor.learning.plan_versions import history, rollback

    version = history(store, "p")[0]
    rollback(store, "p", version["id"], result["revision"])
    assert store.load("p").modules[0].knowledge_points[0].id == "k0"


def test_native_model_change_audit_is_committed_with_project_revision(isolated, monkeypatch):
    from deeptutor.services.storage import postgres_adapter as pg
    from deeptutor.services.storage.postgres_migration import migrate

    store, _, connect = isolated
    migrate(store.db_path)
    # Use a private pool so its maintenance threads stop before pytest exits.
    monkeypatch.setattr(pg, "_pool", None)
    monkeypatch.setattr(pg, "_pool_key", None)
    original = pg.enabled
    monkeypatch.setattr(
        pg,
        "enabled",
        lambda path: Path(path).resolve() == store.db_path.resolve() or original(path),
    )
    try:
        before = store.load("p").version
        run = models.train(store, "p", before)
        assert run["activated"]
        assert store.load("p").version == before + 1
        assert any(e.event_type == "diagnostic.model_activated" for e in store.list_events("p"))
        models.rollback_parameters(store, "p", run["id"])
        assert store.load("p").version == before + 2
        assert any(e.event_type == "diagnostic.model_rolled_back" for e in store.list_events("p"))
    finally:
        if pg._pool is not None:
            pg._pool.close()
        with connect() as c:
            c.execute(
                sql.SQL("DROP SCHEMA {} CASCADE").format(
                    sql.Identifier(pg.schema_name(store.db_path))
                )
            )
