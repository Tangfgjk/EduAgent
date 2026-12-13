"""Exercise the actual personal provider adapter with the network replaced at HTTP."""

import asyncio
import json

import httpx

from deeptutor.learning import diagnostic_agent, training_jobs
from deeptutor.learning.storage import LearningStore
from deeptutor.multi_user import personal_api_models as personal
from tests.capabilities.test_math_teaching import course


def test_personal_model_wire_is_scoped(as_user, mu_isolated_root, tmp_path, monkeypatch):
    monkeypatch.delenv("DEEPTUTOR_CHAT_ENGINE", raising=False)
    captured = []

    async def send(client, request, **kwargs):
        captured.append(
            (request.url.host, request.headers.get("Authorization"), json.loads(request.content))
        )
        content = json.dumps({"action": "keep", "teaching": "explain", "basis": "verify"})
        return httpx.Response(
            200,
            request=request,
            json={
                "id": "mock",
                "object": "chat.completion",
                "created": 1,
                "model": "deepseek-chat",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": content},
                        "finish_reason": "stop",
                    }
                ],
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    monkeypatch.setattr(
        "deeptutor.learning.personal_training.active_parameters", lambda *args: None
    )
    with as_user("learner-a"):
        personal.save("deepseek", "https://personal.invalid/v1", "deepseek-chat", "mock-key-a")
    with as_user("learner-b"):
        assert diagnostic_agent.personal_config() is None
        personal.save("openai", "", "example", "mock-key-b")
    with as_user("learner-a"):
        store = LearningStore(tmp_path / "test-learner")
        p = course()
        p.goal_contract.summary = "PRIVATE-SUMMARY"
        store.save(p)
        result = asyncio.run(training_jobs.plan(store, "math", {"id": "PRIVATE-RUN"}, "job"))
        assert result["status"] == "applied", result
        assert len(captured) == 1
        host, key, body = captured[0]
        assert (host, key) == ("personal.invalid", "Bearer mock-key-a")
        serialized = json.dumps(body, ensure_ascii=False)
        assert not any(
            s in serialized
            for s in ("PRIVATE-", "mock-key-", "learner-a", "learner-b", "一元一次方程")
        )
        messages = body["messages"]
        assert [m["role"] for m in messages] == ["system", "user"]
        assert json.loads(messages[-1]["content"])["focus"] == "k0"
        assert not body.get("tools")
        personal.remove()
        assert diagnostic_agent.personal_config() is None
    with as_user("learner-b"):
        assert diagnostic_agent.personal_config().api_key == "mock-key-b"


def test_student_login_isolates_decision_settings_and_history(seed_user, tmp_path, monkeypatch):
    """Separate real cookie sessions, including projects with identical local names."""
    import secrets

    from fastapi import Depends, FastAPI
    from fastapi.testclient import TestClient

    from deeptutor.api.routers import auth, mastery_path
    from deeptutor.multi_user.context import get_current_user_or_none
    from deeptutor.services import auth as auth_service

    for module in (auth, auth_service):
        monkeypatch.setattr(module, "AUTH_ENABLED", True)
        monkeypatch.setattr(module, "POCKETBASE_ENABLED", False)
    monkeypatch.setattr(auth_service, "AUTH_SECRET", secrets.token_urlsafe(32))
    seed_user("teacher-root", role="admin")
    password = secrets.token_urlsafe(24)
    for name in ("learner-a", "learner-b"):
        record = seed_user(name, password, role="student")
        store = LearningStore(tmp_path / record["id"])
        store.save(course())
        if name == "learner-a":
            p = store.load("math")
            training_jobs.apply_decision(
                store,
                "math",
                training_jobs.PlanDecision(action="keep", reason="check again"),
                p.version,
                "sample",
                audit=dict(request="sample", trigger="training", status="disabled", fields=[]),
            )
    monkeypatch.setattr(
        mastery_path,
        "LearningStore",
        lambda: LearningStore(tmp_path / get_current_user_or_none().id),
    )
    app = FastAPI()
    app.include_router(auth.router, prefix="/api/auth")
    app.include_router(
        mastery_path.router, prefix="/api/mastery-paths", dependencies=[Depends(auth.require_auth)]
    )
    path = "/api/mastery-paths/topics/math/diagnosis/agent"
    with (
        TestClient(app, base_url="https://localhost") as a,
        TestClient(app, base_url="https://localhost") as b,
    ):
        assert a.get(path).status_code == 401
        for client, name in ((a, "learner-a"), (b, "learner-b")):
            response = client.post("/api/auth/login", json={"username": name, "password": password})
            assert response.status_code == 200 and response.json()["role"] == "student"
        initial = a.get(path).json()
        assert len(initial["history"]) == 1
        assert (
            a.post(path, json={"enabled": False, "revision": initial["revision"]}).status_code
            == 200
        )
        assert not a.get(path).json()["enabled"]
        other = b.get(path).json()
        assert other["enabled"] and not other["history"]
