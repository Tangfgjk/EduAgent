"""Task/artifact lifecycle uses the same interface as the learner and native tool."""

import copy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from psycopg import sql
import pytest

from deeptutor.learning import inquiry
from deeptutor.learning.inquiry_jobs import CriterionReply, ReviewReply, review_results
from deeptutor.learning.inquiry_models import InquirySpec
from deeptutor.learning.models import KnowledgePoint, LearningModule, LearningProgress
from deeptutor.learning.storage import LearningStore


def spec(math=True):
    return {
        "title": "义卖套餐方案" if math else "校园无障碍观察报告",
        "problem": "在约束下选择方案并说明依据",
        "deliverable": "可比较、可检验的方案与解释",
        "constraints": ["样例数据须标明来源"],
        "time_budget": "两次30分钟",
        "criteria": [
            {
                "id": "budget",
                "description": "预算不超100",
                "rule": {"left": "quantity * unit_cost", "operator": "le", "right": "budget"},
            }
        ]
        if math
        else [{"id": "argument", "description": "清楚区分观察和建议", "rule": None}],
        "milestones": [
            {
                "id": "draft",
                "title": "比较初稿",
                "deliverable": "保存初步方案与假设",
                "objective_ids": ["k"],
                "depends_on": [],
            },
            {
                "id": "revise",
                "title": "检验后改进",
                "deliverable": "修订方案并解释取舍",
                "objective_ids": ["k"],
                "depends_on": ["draft"],
            },
        ],
    }


@pytest.fixture
def store(tmp_path):
    st = LearningStore(tmp_path / "learning")
    st.save(
        LearningProgress(
            book_id="p",
            name="学生项目",
            wenjin_enabled=True,
            modules=[
                LearningModule(
                    id="m",
                    name="知识目录",
                    order=0,
                    knowledge_points=[
                        KnowledgePoint(id="k", name="建模与理由", type="concept", module_id="m")
                    ],
                )
            ],
        )
    )
    return st


def do(st, action, task_id="", **kwargs):
    return inquiry.command(
        st,
        "p",
        {
            "action": action,
            "source_revision": st.load("p").version,
            "request_id": kwargs.pop("request_id", "request-" + str(st.load("p").version)),
            "task_id": task_id,
            **kwargs,
        },
    )


def confirmed(st, math=True):
    return do(st, "confirm", spec=spec(math))["task"]["id"]


def save(st, tid, content="方案初稿：解释取舍。", values=None, **kwargs):
    run = inquiry.task(st.load("p"), tid)
    mid = kwargs.pop("milestone_id", run.current_milestone)
    prior = inquiry.latest(run, mid)
    return do(
        st,
        "save",
        tid,
        milestone_id=mid,
        parent_version=prior.version if prior else 0,
        content=content,
        values=values or {"quantity": "20", "unit_cost": "4", "budget": "100"},
        **kwargs,
    )


def test_manual_task_can_start_without_upload_and_does_not_grant_ability(store):
    before = store.load("p")
    tid = confirmed(store)
    view = save(store, tid)
    assert view["task"]["state"] == "active"
    assert view["task"]["abilities"][0]["status"] == "needs_confirmation"
    assert store.load("p").learning_evidence == before.learning_evidence
    assert store.load("p").quiz_attempts == before.quiz_attempts
    assert store.load("p").goal_contract is None


def test_agent_proposal_is_not_confirmation_and_ai_draft_cannot_claim_human_authorship(store):
    body = dict(
        action="propose",
        source_revision=store.load("p").version,
        request_id="agent-proposal-1",
        spec=spec(),
    )
    result = inquiry.command(store, "p", body, actor="tutor_model", session_id="s", turn_id="t")
    tid = result["task"]["id"]
    assert result["task"]["contract"] is None
    with pytest.raises(ValueError):
        inquiry.command(
            store, "p", {**body, "action": "confirm", "task_id": tid}, actor="tutor_model"
        )
    do(store, "confirm", tid)
    body = dict(
        action="save",
        source_revision=store.load("p").version,
        request_id="ai-draft-1",
        task_id=tid,
        milestone_id="draft",
        content="AI生成的完整方案",
    )
    result = inquiry.command(store, "p", body, actor="tutor_model", session_id="s", turn_id="t")
    assert result["task"]["artifact"]["contribution"] == "ai_generated"
    edited = save(store, tid, content="我对AI方案作了修改")
    assert edited["task"]["artifact"]["contribution"] == "mixed"
    assert edited["task"]["abilities"][0]["status"] == "needs_confirmation"


def test_version_retry_conflict_history_restore_and_restart(store):
    tid = confirmed(store)
    rev = store.load("p").version
    body = dict(
        action="save",
        source_revision=rev,
        request_id="artifact-save-retry",
        task_id=tid,
        milestone_id="draft",
        parent_version=0,
        content="第一版",
    )
    inquiry.command(store, "p", body)
    inquiry.command(store, "p", body)
    assert len(inquiry.task(store.load("p"), tid).artifacts) == 1
    with pytest.raises(RuntimeError):
        inquiry.command(store, "p", {**body, "request_id": "new-but-stale"})
    save(store, tid, content="第二版")
    restored = do(store, "restore", tid, artifact_version=1, parent_version=2, milestone_id="draft")
    assert restored["task"]["artifact"]["version"] == 3
    assert restored["task"]["artifact"]["content"] == "第一版"
    assert (
        inquiry.load(LearningStore(store.db_path.parent), "p", tid, 2)["task"]["artifact"][
            "content"
        ]
        == "第二版"
    )


def test_budget_error_has_exact_artifact_and_contract_and_does_not_label_student(store):
    tid = confirmed(store)
    save(store, tid, values={"quantity": "30", "unit_cost": "4", "budget": "100"})
    basis = inquiry.review_basis(store.load("p"), tid, 1)
    results = review_results(basis, None)
    assert results[0]["status"] == "revise" and "120" in results[0]["note"]
    inquiry.commit_review(store, "p", basis, "review-request-1", results)
    view = inquiry.load(store, "p", tid)
    assert view["task"]["reviews"][0]["status"] == "needs_revision"
    assert view["task"]["reviews"][0]["artifact_version"] == 1
    assert store.load("p").learning_evidence == []
    save(store, tid, values={"quantity": "20", "unit_cost": "4", "budget": "100"})
    assert inquiry.load(store, "p", tid)["task"]["reviews"] == []
    assert inquiry.load(store, "p", tid, 1)["task"]["reviews"][0]["artifact_version"] == 1


def test_nonmath_review_requires_real_artifact_quotes_and_does_not_certify_personal_ability(store):
    tid = confirmed(store, False)
    save(store, tid, content="观察：入口有一级台阶。建议：测量后考虑无障碍通道。", values={})
    basis = inquiry.review_basis(store.load("p"), tid, 1)
    reply = ReviewReply(
        results=[
            CriterionReply(
                criterion_id="argument",
                status="met",
                quote="观察：入口有一级台阶。",
                note="区分了观察与建议，测量数据仍需核实。",
            )
        ]
    )
    rows = review_results(basis, reply)
    inquiry.commit_review(store, "p", basis, "nonmath-review", rows, "test-only-model")
    assert inquiry.load(store, "p", tid)["task"]["reviews"][0]["status"] == "suggested_ready"
    assert inquiry.load(store, "p", tid)["task"]["abilities"][0]["status"] == "needs_confirmation"
    reply.results[0].quote = "不存在的学生原话"
    with pytest.raises(ValueError):
        review_results(basis, reply)


def test_changed_goal_invalidates_review_without_deleting_old_work(store):
    tid = confirmed(store)
    save(store, tid)
    basis = inquiry.review_basis(store.load("p"), tid, 1)
    inquiry.commit_review(store, "p", basis, "review-context-1", review_results(basis, None))
    from deeptutor.learning.goal_contract import confirm

    confirm(
        store,
        "p",
        revision=store.load("p").version,
        level="apply",
        summary="新的学习目标",
        request_id="goal-changed-123",
    )
    view = inquiry.load(store, "p", tid)
    assert view["task"]["context_changed"] and view["task"]["reviews"][0]["stale"]
    assert view["task"]["artifact"]["content"]
    with pytest.raises(ValueError):
        inquiry.review_basis(store.load("p"), tid, 1)
    do(store, "confirm", tid, spec=spec())
    assert inquiry.load(store, "p", tid)["task"]["reviews"][0]["stale"]


def test_upstream_revision_reopens_dependent_milestone(store):
    tid = confirmed(store)
    save(store, tid)
    do(store, "milestone", tid, milestone_id="draft", status="done")
    do(store, "focus", tid, milestone_id="revise")
    save(store, tid)
    do(store, "milestone", tid, milestone_id="revise", status="done")
    save(store, tid, milestone_id="draft", content="改变了第一阶段假设")
    assert inquiry.task(store.load("p"), tid).milestone_states == {
        "draft": "in_progress",
        "revise": "todo",
    }


def test_pause_resume_finish_and_archive_preserve_artifacts(store):
    tid = confirmed(store)
    save(store, tid)
    do(store, "pause", tid)
    with pytest.raises(ValueError):
        save(store, tid)
    do(store, "resume", tid)
    do(store, "finish", tid)
    assert inquiry.load(store, "p", tid)["task"]["abilities"][0]["status"] == "needs_confirmation"
    do(store, "archive", tid)
    assert len(inquiry.task(store.load("p"), tid).artifacts) == 1
    with pytest.raises(ValueError):
        do(store, "resume", tid)


@pytest.mark.parametrize(
    "formula",
    ["cost + evil()", "__import__('os')", "cost.__class__", "[1,2][0]", "2**100000", "lambda: 1"],
)
def test_task_rules_never_execute_code(store, formula):
    value = spec()
    value["criteria"][0]["rule"]["left"] = formula
    with pytest.raises(ValueError):
        do(store, "confirm", spec=value)


def test_api_rejects_forged_owner_authority_and_stale_writes(store, monkeypatch):
    from deeptutor.api.routers import mastery_path

    monkeypatch.setattr(mastery_path, "LearningStore", lambda: store)
    app = FastAPI()
    app.include_router(mastery_path.router, prefix="/api/mastery-paths")
    client = TestClient(app)
    url = "/api/mastery-paths/topics/p/inquiry"
    body = dict(
        action="confirm",
        source_revision=store.load("p").version,
        request_id="api-contract-1",
        spec=spec(),
    )
    assert client.post(url, json={**body, "owner_id": "someone"}).status_code == 422
    assert client.post(url, json={**body, "actor": "learner"}).status_code == 422
    assert client.post(url, json=body).status_code == 200
    assert client.post(url, json={**body, "request_id": "api-stale-123"}).status_code == 409
    assert client.get(url + "?task_id=foreign").status_code == 404


def test_postgres_workspace_roundtrip_does_not_rewrite_sqlite_origin(store):
    from deeptutor.services.storage.postgres_adapter import connect_raw, schema_name
    from deeptutor.services.storage.postgres_migration import migrate

    migrate(store.db_path)
    try:
        with patch(
            "deeptutor.services.storage.postgres_adapter.enabled",
            side_effect=lambda p: Path(p).resolve() == store.db_path.resolve(),
        ):
            tid = confirmed(store)
            save(store, tid)
            assert (
                inquiry.load(LearningStore(store.db_path.parent), "p", tid)["task"]["artifact"][
                    "version"
                ]
                == 1
            )
        assert store.load("p").inquiry_runs == {}
    finally:
        with connect_raw() as c:
            c.execute(
                sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema_name(store.db_path)))
            )


@pytest.mark.asyncio
async def test_native_tool_is_registered_and_cannot_confirm(store, monkeypatch):
    from deeptutor.capabilities.mastery import MASTERY_TOOL_NAMES, MASTERY_TOOL_TYPES, tools
    from deeptutor.capabilities.mastery.inquiry_tools import MasteryInquiryTool

    assert "mastery_inquiry" in MASTERY_TOOL_NAMES and MasteryInquiryTool in MASTERY_TOOL_TYPES
    monkeypatch.setattr(tools, "_new_service", lambda: SimpleNamespace(store=store))
    tool = MasteryInquiryTool()
    args = dict(
        _mastery_path_id="p",
        _session_id="s",
        _turn_id="t",
        action="propose",
        source_revision=store.load("p").version,
        spec=spec(),
    )
    assert (await tool.execute(**args)).success
    assert not next(iter(store.load("p").inquiry_runs.values())).contracts
    assert not (await tool.execute(**{**args, "action": "confirm"})).success


@pytest.mark.parametrize("delivery", ["get", "post"])
def test_public_ai_artifact_protects_unanswered_independent_question(store, monkeypatch, delivery):
    from deeptutor.learning.models import PendingQuestion
    from deeptutor.learning.service import LearningService

    tid = confirmed(store)
    inquiry.command(
        store,
        "p",
        dict(
            action="save",
            task_id=tid,
            source_revision=store.load("p").version,
            request_id="ai-exposure-save",
            milestone_id="draft",
            content="AI共创的相关方案",
        ),
        actor="tutor_model",
        session_id="s",
        turn_id="t",
    )
    LearningService(store).register_question(
        "p",
        PendingQuestion(
            question_id="q",
            knowledge_point_id="k",
            module_id="m",
            prompt="解释方法",
            expected_answer="方法",
        ),
        session_id="s",
    )
    from deeptutor.api.routers import mastery_path

    monkeypatch.setattr(mastery_path, "LearningStore", lambda: store)
    app = FastAPI()
    app.include_router(mastery_path.router, prefix="/api/mastery-paths")
    client = TestClient(app)
    url = "/api/mastery-paths/topics/p/inquiry"
    if delivery == "get":
        response = client.get(url, params={"task_id": tid})
    else:
        response = client.post(
            url,
            json=dict(
                action="focus",
                task_id=tid,
                source_revision=store.load("p").version,
                request_id="public-artifact-focus",
                milestone_id="draft",
            ),
        )
    assert response.status_code == 200, response.text
    assert store.get_active_interaction("p").question.assistance_used
    first = store.load("p").version
    inquiry.learner_view(store, "p", tid)
    assert store.load("p").version == first
    assert store.load("p").learning_evidence == []


def test_task_artifact_is_bound_to_teach_ai_without_becoming_human_speech(store):
    from deeptutor.learning.teach_ai import create

    tid = confirmed(store)
    save(store, tid, content="本作品中的方案说明")
    value = create(store, "p", "k", "curious", "teaching-bound-123", tid, 1)
    assert value["inquiry_context"]["artifact_version"] == 1
    assert value["inquiry_context"]["content"] == "本作品中的方案说明"
    assert value["messages"][0]["role"] == "ai_student"
    assert "第1版作品" in value["messages"][0]["text"]
    assert store.load("p").learning_evidence == []
