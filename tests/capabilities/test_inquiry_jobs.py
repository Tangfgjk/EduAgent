"""Real PostgreSQL job receipts with isolated model calls and learner state."""

from contextlib import contextmanager
import time
import uuid

from psycopg import sql
import pytest

from deeptutor.learning import inquiry
from deeptutor.learning import inquiry_jobs as jobs
from deeptutor.learning.inquiry_models import InquirySpec
from tests.capabilities.test_inquiry_workspace import confirmed, save, spec

pytest_plugins = ["tests.capabilities.test_inquiry_workspace"]


@pytest.fixture
def queue(store, monkeypatch):
    original = jobs.connection
    schema = "inquiry_acceptance_" + uuid.uuid4().hex
    with original() as c:
        c.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))

    def connection():
        c = original()
        c.execute(sql.SQL("SET search_path TO {},public").format(sql.Identifier(schema)))
        c.commit()
        return c

    monkeypatch.setattr(jobs, "connection", connection)

    @contextmanager
    def owner(_body):
        yield store

    monkeypatch.setattr(jobs, "owner_store", owner)
    yield store, connection
    with original() as c:
        c.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


def submit(store, kind="plan", tid="", version=0, request="job-request-1"):
    return jobs.submit(
        store,
        "p",
        store.load("p").version,
        request,
        kind,
        tid,
        version,
        "设计一个可修改的任务" if kind == "plan" else "",
    )


def test_plan_job_idempotent_submit_cancel_and_reclaim_after_restart(queue):
    st, connect = queue
    first = submit(st)
    assert submit(st)["id"] == first["id"]
    jid, token, body = jobs.claim()
    with connect() as c:
        c.execute("UPDATE wenjin_inquiry_jobs SET lease=%s WHERE id=%s", (time.time() - 1, jid))
    new_jid, new_token, new_body = jobs.claim()
    assert new_jid == jid and new_token != token
    assert not jobs.complete(jid, token, body, {"spec": spec(), "model": "fixture"})
    jobs.control(st, "p", jid, "cancel")
    assert not jobs.complete(jid, new_token, new_body, {"spec": spec(), "model": "fixture"})
    assert not st.load("p").inquiry_runs
    assert jobs.control(st, "p", jid, "retry")["status"] == "queued"


def test_complete_then_crash_replay_does_not_duplicate_task(queue):
    st, connect = queue
    submit(st)
    jid, token, body = jobs.claim()
    # Simulate aggregate commit followed by a process loss before the queue receipt.
    inquiry.command(
        st,
        "p",
        dict(action="propose", source_revision=body["revision"], request_id=jid, spec=spec()),
        actor="tutor_model",
    )
    replay = jobs.execute(body)
    assert replay["already_committed"]
    assert jobs.complete(jid, token, body, replay)
    assert len(st.load("p").inquiry_runs) == 1
    assert jobs.listing(st, "p")[0]["status"] == "completed"
    assert not next(iter(st.load("p").inquiry_runs.values())).contracts


def test_review_complete_is_version_bound_and_replay_safe(queue):
    st, _ = queue
    tid = confirmed(st)
    save(st, tid)
    submitted = submit(st, "review", tid, 1)
    jid, token, body = jobs.claim()
    result = jobs.execute(body)
    assert jobs.complete(jid, token, body, result)
    assert jobs.listing(st, "p")[0]["review_id"] == submitted["id"]
    assert len(inquiry.task(st.load("p"), tid).reviews) == 1
    assert jobs.execute(body)["already_committed"]
    assert st.load("p").learning_evidence == []


def test_invalid_model_quote_cannot_commit_artifact_approval(queue, monkeypatch):
    st, _ = queue
    tid = confirmed(st, False)
    save(st, tid, content="观察和建议各有边界。")

    async def reply(kind, payload):
        assert kind == "review"
        return jobs.ReviewReply(
            results=[
                jobs.CriterionReply(
                    criterion_id="argument", status="met", quote="伪造引用", note="测试输出"
                )
            ]
        ), "test-only"

    monkeypatch.setattr(jobs, "model_reply", reply)
    submit(st, "review", tid, 1)
    _, _, body = jobs.claim()
    with pytest.raises(ValueError):
        jobs.execute(body)
    assert not inquiry.task(st.load("p"), tid).reviews


def test_jobs_do_not_expose_owner_roots_or_model_payloads_and_are_scope_bound(queue, tmp_path):
    st, _ = queue
    job = submit(st)
    assert not {"owner", "workspace", "basis", "scope", "request"} & set(job)
    from deeptutor.learning.models import LearningProgress
    from deeptutor.learning.storage import LearningStore

    other = LearningStore(tmp_path / "other")
    other.save(LearningProgress(book_id="p"))
    assert jobs.listing(other, "p") == []
    with pytest.raises(LookupError):
        jobs.control(other, "p", job["id"], "cancel")


def test_submitted_review_retains_old_version_if_new_work_is_saved(queue):
    st, _ = queue
    tid = confirmed(st)
    save(st, tid)
    submit(st, "review", tid, 1)
    jid, token, body = jobs.claim()
    save(
        st,
        tid,
        content="新版本已修改",
        values={"quantity": "30", "unit_cost": "4", "budget": "100"},
    )
    assert jobs.complete(jid, token, body, jobs.execute(body))
    assert inquiry.load(st, "p", tid)["task"]["reviews"] == []
    assert inquiry.load(st, "p", tid, 1)["task"]["reviews"][0]["artifact_version"] == 1
