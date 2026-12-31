"""Tests for personal memory export and explicit local-to-cloud project migration."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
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


def test_atomic_resume_and_replay_after_target_edit(tmp_path, monkeypatch):
    monkeypatch.setenv("WENJIN_HOME", str(tmp_path))
    src, dst = LearningStore(tmp_path / "src"), LearningStore(tmp_path / "dst")
    pid, _ = _seed_local_project(src)
    original = "先看例子" * 100
    UpdateLearningProfile(
        project_id=pid, revision=src.load(pid).version, preferences=original, confirmed=True
    ).run(src)
    bundle = export_memory_bundle(src, pid)
    assert bundle["learner_profile"]["preferences"] == original
    checkpoints = bundle["companion_sessions"]
    checkpoints[0]["updated_at"] = 200.0
    other = next(
        o["name"]
        for o in bundle["project"]["objectives"]
        if o["name"] != checkpoints[0]["objective_name"]
    )
    checkpoints.append(dict(checkpoints[0], objective_name=other, updated_at=100.0, hints_given=99))

    def migrate():
        return migrate_bundle_to_store(bundle, dst, migration_id="retry", confirmed=True)

    with pytest.raises(ValueError):
        migrate()
    assert not dst.list_topic_snapshots(status="active")
    checkpoints[-1]["hints_given"] = 1
    with ThreadPoolExecutor(max_workers=2) as executor:
        first, second = executor.submit(migrate), executor.submit(migrate)
        receipt = first.result()
        assert second.result() == receipt
    assert len(dst.list_topic_snapshots(status="active")) == 1
    target = receipt["target_project_id"]
    sessions = LearningSession(project_id=target).run(dst)["sessions"]
    assert [s["updated_at"] for s in sessions] == [200, 100]
    assert dst.load(target).process_notes[0].at == bundle["process_notes"][0]["at"]
    dash = LearningDashboard(project_id=target, intent="resume").run(dst)
    assert dash["next"]["action"] == "resume_session"
    assert dash["next_objective_id"] == sessions[0]["objective_id"]
    assert dash["path"][0] == dash["next"]
    review = LearningDashboard(project_id=target, intent="review").run(dst)
    assert review["path"] == [] and review["next"]["action"] == "wait"
    assert sessions[0]["topic_focus"] not in str(dash["path"])
    edited = UpdateLearningProfile(
        project_id=target, revision=dash["revision"], preferences="新偏好", confirmed=True
    ).run(dst)
    bundle["exported_at"] += 1
    assert migrate() == receipt
    bundle["learner_profile"]["preferences"] = "再次变更"
    with pytest.raises(RuntimeError):
        migrate()
    assert dst.load(target).version == edited["revision"]
    assert dst.load(target).learner_profile.preferences == "新偏好"
    StartCheck(project_id=target, objective_id=sessions[1]["objective_id"], confirmed=True).run(dst)
    kp = next(
        k
        for m in dst.load(target).modules
        for k in m.knowledge_points
        if k.id == sessions[1]["objective_id"]
    )
    LearningService(dst).register_question(
        target,
        PendingQuestion(
            question_id="target-q",
            prompt="3 > 2?",
            expected_answer="True",
            evidence_kind="application",
            knowledge_point_id=kp.id,
            module_id=kp.module_id,
        ),
        session_id="target-session",
    )
    assert (
        LearningDashboard(project_id=target, intent="resume").run(dst)["next"]["action"]
        == "pending"
    )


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
        assert (
            migrate_bundle_via_api(bundle, client_a, migration_id="cloud-mig-1", confirmed=True)
            == res
        )
        assert res["sessions_migrated"] == 1 and res["mastery_evidence_forged"] is False
        path = "/api/mastery-paths/companion/import_learning_memory"
        request = dict(bundle=bundle, migration_id="cloud-mig-1", confirmed=True)
        assert client_a.post(path, json=request | {"confirmed": 1}).status_code == 422
        changed = dict(bundle, learner_profile={"preferences": "改动"})
        assert client_a.post(path, json=request | {"bundle": changed}).status_code == 409
        dashboard = client_a.post(
            "/api/mastery-paths/companion/get_learning_dashboard",
            json={"project_id": res["target_project_id"], "intent": "resume"},
        ).json()
        assert dashboard["next"]["action"] == "resume_session"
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
