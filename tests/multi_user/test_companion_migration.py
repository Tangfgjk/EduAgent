"""Tests for personal memory export and explicit local-to-cloud project migration."""

from __future__ import annotations

import secrets

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
import pytest

from wenjin.api.routers import auth, mastery_path
from wenjin.learning.companion import (
    ConfirmGoal,
    CreateProject,
    LearningDashboard,
    LearningSession,
    SaveLearningSession,
    SaveNote,
    StartCheck,
    UpdateLearningProfile,
)
from wenjin.learning.companion_migration import (
    BUNDLE_SCHEMA,
    export_memory_bundle,
    migrate_bundle_to_store,
    migrate_bundle_via_api,
    render_memory_markdown,
)
from wenjin.learning.models import PendingQuestion
from wenjin.learning.service import LearningService
from wenjin.learning.storage import LearningStore
from wenjin.multi_user.context import get_current_user_or_none
from wenjin.services import auth as auth_service


def _seed_local_project(store: LearningStore) -> tuple[str, str]:
    created = CreateProject(
        name="Python 循环与条件",
        goal="独立编写包含条件分支和循环的程序",
        objectives=["条件判断", "循环控制"],
        request_id="seed-local-001",
        confirmed=True,
    ).run(store)
    pid = created["project_id"]
    p = store.load(pid)
    kp0 = p.modules[0].knowledge_points[0]
    kp1 = p.modules[0].knowledge_points[1]

    rev = ConfirmGoal(
        project_id=pid,
        revision=created["revision"],
        level="apply",
        summary="独立编写条件分支与循环程序",
        request_id="seed-goal-001",
        confirmed=True,
    ).run(store)["revision"]
    rev = UpdateLearningProfile(
        project_id=pid,
        revision=rev,
        prior_knowledge="学过变量",
        preferences="先看生活例子再做题",
        time_budget="每天20分钟",
        confirmed=True,
    ).run(store)["revision"]
    rev = SaveNote(
        project_id=pid,
        revision=rev,
        request_id="seed-note-001",
        kind="reflect",
        text="容易混淆 break 和 continue",
        next_step="写两段小循环对比输出",
        confirmed=True,
    ).run(store)["revision"]
    rev = SaveLearningSession(
        project_id=pid,
        revision=rev,
        objective_id=kp1.id,
        request_id="seed-sess-001",
        activity="tutoring",
        stage="guided_hint",
        topic_focus="break 与 continue 的执行差异",
        last_prompt="循环遇到 continue 时下一行还执行吗？",
        learner_response_summary="误以为会退出整个循环",
        hints_given=1,
        unresolved_question="嵌套循环里 break 只跳出哪一层",
        next_step="用两层循环示例验证 break 作用范围",
        source_client="workbuddy",
        confirmed=True,
    ).run(store)["revision"]

    # Add a local independent check success to verify it is referenced, never forged on cloud
    StartCheck(project_id=pid, objective_id=kp0.id, confirmed=True).run(store)
    svc = LearningService(store)
    svc.register_question(
        pid,
        PendingQuestion(
            question_id="local-q1",
            prompt="3 > 2 的结果是？",
            expected_answer="True",
            evidence_kind="application",
            knowledge_point_id=kp0.id,
            module_id=kp0.module_id,
        ),
        session_id="local-sess",
    )
    svc.record_question_answer(pid, "True", interaction_id="local-q1", session_id="local-sess")
    svc.grade_interaction(pid, question_id="local-q1", answer="True", session_id="local-sess")
    return pid, kp1.id


def test_export_and_local_to_local_migration_idempotent(tmp_path, monkeypatch):
    monkeypatch.setenv("WENJIN_HOME", str(tmp_path))
    src_store = LearningStore(tmp_path / "src/learning")
    dst_store = LearningStore(tmp_path / "dst/learning")
    pid, _ = _seed_local_project(src_store)

    bundle = export_memory_bundle(src_store, pid)
    assert bundle["schema"] == BUNDLE_SCHEMA
    assert bundle["project"]["name"] == "Python 循环与条件"
    assert bundle["goal_contract"]["level"] == "apply"
    assert bundle["learner_profile"]["preferences"] == "先看生活例子再做题"
    assert len(bundle["process_notes"]) == 1
    assert len(bundle["companion_sessions"]) == 1
    assert bundle["local_evidence_reference"]["not_transferred_as_mastery_evidence"] is True
    assert bundle["local_evidence_reference"]["objectives"][0]["independent_correct"] == 1

    md = render_memory_markdown(bundle)
    assert "Python 循环与条件" in md
    assert "break 与 continue 的执行差异" in md
    assert "不作为云端独立掌握证明" in md

    with pytest.raises(ValueError):
        migrate_bundle_to_store(bundle, dst_store, migration_id="mig-1", confirmed=False)

    first = migrate_bundle_to_store(bundle, dst_store, migration_id="mig-1", confirmed=True)
    assert first["goal_migrated"] and first["profile_migrated"]
    assert first["notes_migrated"] == 1 and first["sessions_migrated"] == 1
    assert first["mastery_evidence_forged"] is False

    # Re-running with the same migration_id is idempotent and creates no duplicates
    second = migrate_bundle_to_store(bundle, dst_store, migration_id="mig-1", confirmed=True)
    assert second["target_project_id"] == first["target_project_id"]
    assert second["revision"] == first["revision"]

    migrated = dst_store.load(first["target_project_id"])
    assert migrated is not None
    # Strict evidence boundary: local scores must NEVER become target mastery evidence
    assert not migrated.learning_evidence
    assert not migrated.quiz_attempts
    # Original note + 1 provenance summary note
    assert len(migrated.process_notes) == 2
    assert "未直接计入云端掌握度" in migrated.process_notes[-1].text

    dash = LearningDashboard(project_id=first["target_project_id"]).run(dst_store)
    assert dash["goal"]["confirmed"] and dash["active_sessions_count"] == 1
    assert dash["profile"]["preferences"] == "先看生活例子再做题"
    sess = LearningSession(project_id=first["target_project_id"]).run(dst_store)
    assert sess["total"] == 1
    assert sess["sessions"][0]["unresolved_question"] == "嵌套循环里 break 只跳出哪一层"


def test_local_to_cloud_api_migration_and_isolation(tmp_path, seed_user, monkeypatch):
    monkeypatch.setenv("WENJIN_HOME", str(tmp_path))
    for mod in (auth, auth_service):
        monkeypatch.setattr(mod, "AUTH_ENABLED", True)
        monkeypatch.setattr(mod, "POCKETBASE_ENABLED", False)
    monkeypatch.setattr(auth_service, "AUTH_SECRET", secrets.token_urlsafe(32))
    seed_user("teacher-root", role="admin")
    user_a = seed_user("student-a", role="student")
    user_b = seed_user("student-b", role="student")
    tok_a = auth_service.create_token("student-a", "student", user_a["id"])
    tok_b = auth_service.create_token("student-b", "student", user_b["id"])

    monkeypatch.setattr(
        mastery_path,
        "LearningStore",
        lambda: LearningStore(tmp_path / "cloud" / get_current_user_or_none().id),
    )
    app = FastAPI()
    app.include_router(
        mastery_path.router, prefix="/api/mastery-paths", dependencies=[Depends(auth.require_auth)]
    )

    local_store = LearningStore(tmp_path / "local/learning")
    pid, _ = _seed_local_project(local_store)
    bundle = export_memory_bundle(local_store, pid)

    with TestClient(
        app,
        base_url="https://school.example",
        headers={"Authorization": "Bearer " + tok_a},
    ) as client_a:
        res = migrate_bundle_via_api(bundle, client_a, migration_id="cloud-mig-1", confirmed=True)
        assert res["sessions_migrated"] == 1 and res["mastery_evidence_forged"] is False
        # Cloud account A reads back the migrated session checkpoint
        got = client_a.post(
            "/api/mastery-paths/companion/get_learning_session",
            json={"project_id": res["target_project_id"]},
        )
        assert got.status_code == 200
        assert got.json()["total"] == 1
        assert got.json()["sessions"][0]["topic_focus"] == "break 与 continue 的执行差异"

    # Cloud account B cannot see Student A's migrated project or session
    with TestClient(
        app,
        base_url="https://school.example",
        headers={"Authorization": "Bearer " + tok_b},
    ) as client_b:
        denied = client_b.post(
            "/api/mastery-paths/companion/get_learning_session",
            json={"project_id": res["target_project_id"]},
        )
        assert denied.status_code == 404
