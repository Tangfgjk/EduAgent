"""The MCP client has no authority to select a web account or certify answers."""

import asyncio
import json
from pathlib import Path
import secrets
import sys

from fastapi import Depends, FastAPI
import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.shared.memory import create_connected_server_and_client_session
import pytest

from wenjin.api.routers import auth, mastery_path
from wenjin.learning.companion import OPERATIONS
from wenjin.learning.models import PendingQuestion
from wenjin.learning.service import LearningService
from wenjin.learning.storage import LearningStore
from wenjin.mcp_server import CARD_MIME, CARD_URI, create_server, validate_origin
from wenjin.multi_user.context import get_current_user_or_none
from wenjin.services import auth as auth_service

NEW = dict(
    name="代数",
    goal="用方程解应用题",
    objectives=["代入", "消元"],
    request_id="create-123",
    confirmed=True,
)


async def call(session, tool, **args):
    result = await session.call_tool(tool, args)
    assert not result.isError, result.content
    return result.structuredContent


def test_stdio_two_clients(tmp_path):
    async def run():
        params = StdioServerParameters(
            command=sys.executable,
            args=[
                "-I",
                str(Path(__file__).resolve().parents[2] / "integrations/run_mcp.py"),
                "--home",
                str(tmp_path),
            ],
            cwd=tmp_path,
        )
        async with stdio_client(params) as streams, ClientSession(*streams) as a:
            await a.initialize()
            tools = (await a.list_tools()).tools
            assert {t.name for t in tools} == set(OPERATIONS) | {
                "open_workspace",
                "open_learning_session",
            }
            assert [t.name for t in tools if t.meta and t.meta.get("ui")] == ["get_check_summary"]
            card = next(t for t in tools if t.name == "get_check_summary")
            assert card.meta["ui"]["resourceUri"] == CARD_URI
            resources = (await a.list_resources()).resources
            assert [(str(r.uri), r.mimeType) for r in resources] == [(CARD_URI, CARD_MIME)]
            html = (await a.read_resource(resources[0].uri)).contents[0]
            assert html.mimeType == CARD_MIME and "ui/initialize" in html.text
            assert "https://" not in html.text and "innerHTML" not in html.text
            assert {t.name for t in tools if t.annotations.readOnlyHint} == {
                "list_projects",
                "get_next_step",
                "get_learning_dashboard",
                "get_learning_session",
                "get_mistakes",
                "get_diagnosis",
                "get_check_summary",
                "open_workspace",
            }
            for bad in (
                dict(confirmed=False),
                dict(confirmed=1),
                dict(user_id="other"),
                dict(objectives=[" "]),
            ):
                assert (await a.call_tool("create_project", NEW | bad)).isError
            assert (await call(a, "list_projects"))["total"] == 0
            p = await call(a, "create_project", **NEW)
            assert p == await call(a, "create_project", **NEW)
            assert (await a.call_tool("create_project", NEW | {"name": "other"})).isError
            pid = p["project_id"]
            assert (await a.call_tool("open_workspace", {"project_id": "missing"})).isError
            launch = await call(a, "open_workspace", project_id=pid)
            assert not launch["allow_checks"]
            assert (await a.call_tool("open_learning_session", {"project_id": pid})).isError
            assert (await call(a, "open_learning_session", project_id=pid, confirmed=True))[
                "allow_checks"
            ]
            url, ticket = launch["workspace_url"].split("/#")
            assert url.startswith("http://127.0.0.1:") and launch["single_use"]
            async with httpx.AsyncClient(
                base_url=url, trust_env=False, headers={"Origin": url}
            ) as browser:
                page = await browser.get("/")
                assert page.status_code == 200 and pid not in page.text
                assert page.headers["Cache-Control"] == "no-store"
                assert "frame-ancestors 'none'" in page.headers["Content-Security-Policy"]
                assert (await browser.post("/overview")).status_code == 401
                browser.headers["Authorization"] = "Bearer " + ticket
                for headers in ({"Origin": "https://example.org"}, {"Host": "example.org"}):
                    assert (await browser.post("/session", headers=headers)).status_code == 403
                assert (await browser.post("/overview")).status_code == 401
                auth = (await browser.post("/session")).json()
                assert (await browser.post("/session")).status_code == 401
                browser.headers["Authorization"] = "Bearer " + auth["session"]
                initial = (await browser.post("/overview")).json()
                assert initial["project_id"] == pid and not initial["goal"]["confirmed"]
                assert (await browser.post("/overview?project_id=other")).status_code == 404
                assert (await browser.post("/save_learning_note")).status_code == 404
                assert (await browser.get("/overview")).status_code == 403
            goal = dict(
                project_id=pid,
                revision=p["revision"],
                level="apply",
                summary=NEW["goal"],
                request_id="goal-123",
                confirmed=True,
            )
            g = await call(a, "confirm_goal", **goal)
            assert g == await call(a, "confirm_goal", **goal)
            note = dict(
                project_id=pid,
                revision=g["revision"],
                kind="reflect",
                text="代入时忘记括号",
                next_step="先检查符号",
                request_id="save-123",
                confirmed=True,
            )
            saved = await call(a, "save_learning_note", **note)
            async with httpx.AsyncClient(
                base_url=url,
                trust_env=False,
                headers={"Origin": url, "Authorization": "Bearer " + auth["session"]},
            ) as browser:
                fresh = (await browser.post("/overview")).json()
                assert fresh["revision"] == saved["revision"] and fresh["goal"]["confirmed"]
                assert note["text"] not in str(fresh)
            assert saved == await call(a, "save_learning_note", **note)
            assert (
                await a.call_tool("save_learning_note", note | {"request_id": "stale-123"})
            ).isError
            assert (await a.call_tool("get_next_step", {"project_id": "../private"})).isError
        async with stdio_client(params) as streams, ClientSession(*streams) as b:
            await b.initialize()
            step = await call(b, "get_next_step", project_id=pid)
            assert step["last_self_report"]["text"] == note["text"]
            assert step["goal"]["confirmed"]
            dash = await call(b, "get_learning_dashboard", project_id=pid)
            assert dash["project_id"] == pid and dash["goal"]["confirmed"]
            assert dash["last_self_report"]["text"] == note["text"]
            assert dash["total"] == 2 and dash["mistakes_total"] == 0 and dash["achieved_count"] == 0
            assert dash["path"] and dash["path"][0]["objective_id"] == dash["next_objective_id"]
            assert dash["supports_bookmarks"] is True
            mistakes_empty = await call(b, "get_mistakes", project_id=pid)
            assert mistakes_empty["total"] == 0 and not mistakes_empty["pending"]
            assert (
                await b.call_tool(
                    "update_learning_profile",
                    {"project_id": pid, "revision": dash["revision"], "confirmed": True},
                )
            ).isError
            prof = await call(
                b,
                "update_learning_profile",
                project_id=pid,
                revision=dash["revision"],
                preferences="先给生活例子再追问步骤",
                prior_knowledge="学过一元一次方程",
                confirmed=True,
            )
            assert prof["saved"] and prof["basis"] == "learner_self_report"
            assert prof["profile"]["preferences"] == "先给生活例子再追问步骤"
            dash_after = await call(b, "get_learning_dashboard", project_id=pid)
            assert dash_after["profile"]["preferences"] == "先给生活例子再追问步骤"
            assert dash_after["space_label"] and dash_after["active_sessions_count"] == 0
            obj0 = dash_after["objectives"][0]["objective_id"]
            sess_args = dict(
                project_id=pid,
                revision=dash_after["revision"],
                objective_id=obj0,
                request_id="sess-save-123",
                activity="tutoring",
                stage="guided_hint",
                topic_focus="代入法去括号变号",
                last_prompt="把 y = 2x - 1 代入 3x - 2y = 5 时括号怎么去？",
                learner_response_summary="漏乘了 -2 到 -1",
                hints_given=1,
                unresolved_question="负负得正何时生效",
                next_step="换一道同类系数题独立去括号",
                source_client="codex",
                confirmed=True,
            )
            saved_sess = await call(b, "save_learning_session", **sess_args)
            assert saved_sess["saved"] and saved_sess["basis"] == "learning_session_checkpoint"
            # Idempotent retry with same request_id + payload returns same revision
            assert (await call(b, "save_learning_session", **sess_args))["revision"] == saved_sess[
                "revision"
            ]
            # Conflicting payload with same request_id is rejected
            assert (
                await b.call_tool(
                    "save_learning_session", sess_args | {"topic_focus": "另一个焦点"}
                )
            ).isError
            dash_with_sess = await call(b, "get_learning_dashboard", project_id=pid)
            continued = await call(b, "get_learning_dashboard", project_id=pid, intent="resume")
            assert continued["next"]["action"] == "resume_session"
            assert continued["next_objective_id"] == obj0
            assert dash_with_sess["active_sessions_count"] == 1
            assert dash_with_sess["objectives"][0]["has_session_checkpoint"] is True
            resumed = await call(b, "get_learning_session", project_id=pid, objective_id=obj0)
            assert resumed["total"] == 1 and resumed["sessions"][0]["topic_focus"] == "代入法去括号变号"
            assert resumed["sessions"][0]["source_client"] == "codex"
            cleared = await call(
                b,
                "clear_learning_session",
                project_id=pid,
                revision=saved_sess["revision"],
                objective_id=obj0,
                confirmed=True,
            )
            assert cleared["cleared"] and cleared["removed"] == 1
            assert (await call(b, "get_learning_session", project_id=pid))["total"] == 0
            result = await b.call_tool("get_check_summary", {"project_id": pid})
            assert result.meta["ui"]["resourceUri"] == CARD_URI
            summary = result.structuredContent
            assert summary == json.loads(result.content[0].text)
            assert summary["name"] == NEW["name"] and summary["level"] == "apply"
            assert summary["next_objective_id"] == step["next"]["objective_id"]
            assert pid not in html.text and note["text"] not in str(summary)
            target = dict(project_id=pid, objective_id=summary["objectives"][0]["objective_id"])
            diagnosis = await call(b, "get_diagnosis", **target)
            assert not diagnosis["evidence"]["goal_achieved"]
            assert diagnosis["bkt"]["n"] == 0
            check = await call(b, "start_check", **target, confirmed=True)
            assert check["phase"] == "initial"
            revision = (await call(b, "get_next_step", project_id=pid))["revision"]
            assert check == await call(b, "start_check", **target, confirmed=True)
            assert (await call(b, "get_next_step", project_id=pid))["revision"] == revision
            assert (await call(b, "get_check_summary", project_id=pid))["objectives"][0][
                "status"
            ] == "in_progress"
            assert (
                await b.call_tool("start_check", target | {"confirmed": True, "grade": "correct"})
            ).isError
        state = LearningStore(tmp_path / "learning").load(pid)
        assert len(state.process_notes) == 1
        assert not state.learning_evidence and not state.quiz_attempts

    asyncio.run(run())


def test_workspace_expiry_and_scope(tmp_path, monkeypatch):
    monkeypatch.setenv("WENJIN_HOME", str(tmp_path))
    from wenjin.learning import workspace_server as ws
    from wenjin.learning.companion import CreateProject

    async def run():
        store = LearningStore(tmp_path / "learning")
        a = CreateProject(**NEW).run(store)["project_id"]
        b = CreateProject(**(NEW | {"request_id": "create-456"})).run(store)["project_id"]
        workspace = ws.Workspace(store)

        async def issue():
            result = await workspace.issue(ws.OpenWorkspace(project_id=a))
            return {"Authorization": "Bearer " + result["workspace_url"].split("#")[1]}

        try:
            monkeypatch.setattr(ws, "TICKET_SECONDS", 0)
            expired = await issue()
            monkeypatch.setattr(ws, "TICKET_SECONDS", 60)
            async with httpx.AsyncClient(
                base_url=workspace.origin, headers={"Origin": workspace.origin}, trust_env=False
            ) as client:
                assert (await client.post("/session", headers=expired)).status_code == 401
                for ttl in (0, 60):
                    monkeypatch.setattr(ws, "SESSION_SECONDS", ttl)
                    session = (await client.post("/session", headers=await issue())).json()
                    client.headers["Authorization"] = "Bearer " + session["session"]
                    assert (await client.post("/overview")).status_code == (200 if ttl else 401)
                for pid in (a, b):
                    point = ws.overview(store, pid)["objectives"][0]["objective_id"]
                    r = await client.post("/diagnosis", params={"objective_id": point})
                    assert r.status_code == (200 if pid == a else 404)
        finally:
            await workspace.close()
        assert not workspace.sessions and not workspace.tickets

    asyncio.run(run())


def test_web_mcp_authenticated_users(tmp_path, seed_user, monkeypatch):
    monkeypatch.setenv("WENJIN_HOME", str(tmp_path))
    for mod in (auth, auth_service):
        monkeypatch.setattr(mod, "AUTH_ENABLED", True)
        monkeypatch.setattr(mod, "POCKETBASE_ENABLED", False)
    monkeypatch.setattr(auth_service, "AUTH_SECRET", secrets.token_urlsafe(32))
    seed_user("teacher-root", role="admin")
    tokens = []
    users = []
    for name in ("student-a", "student-b"):
        user = seed_user(name, role="student")
        users.append(user["id"])
        tokens.append(auth_service.create_token(name, "student", user["id"]))
    monkeypatch.setattr(
        mastery_path,
        "LearningStore",
        lambda: LearningStore(tmp_path / get_current_user_or_none().id),
    )
    app = FastAPI()
    app.include_router(
        mastery_path.router, prefix="/api/mastery-paths", dependencies=[Depends(auth.require_auth)]
    )

    async def run():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://localhost"
        ) as client:
            server = create_server(client=client, web="https://school.example")
            async with create_connected_server_and_client_session(server) as session:
                assert (await session.call_tool("list_projects", {})).isError
                client.headers["Authorization"] = "Bearer " + tokens[0]
                pid = (await call(session, "create_project", **NEW))["project_id"]
                listed = await call(session, "list_projects")
                assert listed["space_label"] == "问津云端账号"
                assert listed["projects"][0]["project_url"] == f"https://school.example/learning/projects/{pid}"
                assert (await client.get("/api/mastery-paths/topics/index")).json()["topics"][0][
                    "path_id"
                ] == pid
                store = LearningStore(tmp_path / users[0])
                p = store.load(pid)
                kp = p.modules[0].knowledge_points[0]
                target = dict(project_id=pid, objective_id=kp.id)
                check = await call(session, "start_check", **target, confirmed=True)
                assert check["check_url"].endswith(f"/{pid}/checks?objective={kp.id}")
                service = LearningService(store)
                question = PendingQuestion(
                    question_id="q",
                    prompt="PRIVATE_PROMPT: 2x = 10",
                    expected_answer="5",
                    evidence_kind="application",
                    knowledge_point_id=kp.id,
                    module_id=kp.module_id,
                )
                service.register_question(pid, question, session_id="lesson")
                step = await call(session, "get_next_step", project_id=pid)
                assert step["pending"] and "PRIVATE_" not in json.dumps(step)
                pending_dash = await call(session, "get_learning_dashboard", project_id=pid)
                assert pending_dash["pending"] and pending_dash["last_self_report"] is None
                assert pending_dash["next"]["action"] == "pending"
                assert "PRIVATE_" not in json.dumps(pending_dash)
                blocked_mistakes = await call(session, "get_mistakes", project_id=pid)
                assert blocked_mistakes["pending"] and blocked_mistakes["mistakes"] == []
                assert "PRIVATE_" not in json.dumps(blocked_mistakes)
                blocked_sess = await call(session, "get_learning_session", project_id=pid)
                assert blocked_sess["pending"] and blocked_sess["sessions"] == []
                assert (
                    await session.call_tool(
                        "save_learning_session",
                        {
                            "project_id": pid,
                            "revision": pending_dash["revision"],
                            "objective_id": kp.id,
                            "request_id": "blocked-sess-1",
                            "topic_focus": "核查期间禁存",
                            "confirmed": True,
                        },
                    )
                ).isError
                assert (
                    await session.call_tool(
                        "update_learning_profile",
                        {
                            "project_id": pid,
                            "revision": pending_dash["revision"],
                            "preferences": "核查期间不允许修改画像",
                            "confirmed": True,
                        },
                    )
                ).isError
                assert (await call(session, "start_check", **target, confirmed=True))["pending"]
                service.record_question_answer(pid, "4", interaction_id="q", session_id="lesson")
                service.grade_interaction(pid, question_id="q", answer="4", session_id="lesson")
                mistakes_after_wrong = await call(session, "get_mistakes", project_id=pid)
                assert mistakes_after_wrong["total"] == 1
                assert mistakes_after_wrong["mistakes"][0]["learner_answer"] == "4"
                assert "expected_answer" not in mistakes_after_wrong["mistakes"][0]
                retry_check = await call(session, "start_check", **target, confirmed=True)
                assert retry_check["phase"] == "initial"
                question2 = PendingQuestion(
                    question_id="q2",
                    prompt="PRIVATE_PROMPT_2: 3x = 15",
                    expected_answer="5",
                    evidence_kind="application",
                    knowledge_point_id=kp.id,
                    module_id=kp.module_id,
                )
                service.register_question(pid, question2, session_id="lesson2")
                service.record_question_answer(pid, "5", interaction_id="q2", session_id="lesson2")
                service.grade_interaction(pid, question_id="q2", answer="5", session_id="lesson2")
                report = await call(session, "get_check_summary", project_id=pid)
                row = report["objectives"][0]
                assert row["latest_result"] == "correct" and row["independent_successes"] == 1
                assert row["phase"] == "review" and row["status"] == "waiting" and row["due_at"]
                assert not row["goal_achieved"]
                diagnosis = await call(session, "get_diagnosis", **target)
                assert diagnosis["bkt"]["n"] == 1
                dash = await call(session, "get_learning_dashboard", project_id=pid)
                assert dash["mistakes_total"] == 0 and dash["objectives"][0]["independent_correct"] == 1
                assert (await call(session, "get_mistakes", project_id=pid))["total"] == 0
                assert "PRIVATE_" not in json.dumps([report, diagnosis, dash])
                assert (
                    await session.call_tool("start_check", target | {"confirmed": True})
                ).isError
                client.headers["Authorization"] = "Bearer " + tokens[1]
                assert (await call(session, "list_projects"))["total"] == 0
                assert (await session.call_tool("get_next_step", {"project_id": pid})).isError
                assert (
                    await session.call_tool("get_learning_dashboard", {"project_id": pid})
                ).isError
                assert (
                    await session.call_tool("start_check", target | {"confirmed": True})
                ).isError
                assert (
                    await client.post(
                        "/api/mastery-paths/companion/list_projects", json={"user_id": users[0]}
                    )
                ).status_code == 422
                client.headers["Authorization"] = "Bearer invalid"
                assert (await session.call_tool("list_projects", {})).isError
                monkeypatch.setattr(auth, "AUTH_ENABLED", False)
                assert (await session.call_tool("list_projects", {})).isError

    asyncio.run(run())


@pytest.mark.parametrize(
    "url",
    [
        "http://school.example",
        "https://name:password@site.example",
        "https://site.example/?token=abc",
        "file:///data",
    ],
)
def test_reject_unsafe_api_origin(url):
    with pytest.raises(ValueError):
        validate_origin(url)


def test_mcp_prompts_and_usage_event_callback(tmp_path):
    store = LearningStore(tmp_path / "learning")
    recorded = []
    server = create_server(
        store=store,
        on_event=lambda name, outcome, ms: recorded.append((name, outcome, ms)),
    )

    async def run():
        async with create_connected_server_and_client_session(server) as session:
            listed = await session.list_prompts()
            names = [p.name for p in listed.prompts]
            assert names == ["start-learning", "resume-learning", "review-mistakes", "teach-ai"]

            start = await session.get_prompt("start-learning", {"topic": "线性代数"})
            assert "线性代数" in start.messages[0].content.text
            assert "一次确认" in start.messages[0].content.text

            resume = await session.get_prompt("resume-learning", {})
            assert "教学断点" in resume.messages[0].content.text

            review = await session.get_prompt("review-mistakes", {"topic": "Python"})
            assert "Python" in review.messages[0].content.text

            teach = await session.get_prompt("teach-ai", {"concept": "递归"})
            assert "递归" in teach.messages[0].content.text

            await call(session, "list_projects")

    asyncio.run(run())
    assert [item[:2] for item in recorded] == [
        ("prompt:start-learning", "ok"),
        ("prompt:resume-learning", "ok"),
        ("prompt:review-mistakes", "ok"),
        ("prompt:teach-ai", "ok"),
        ("list_projects", "ok"),
    ]
    assert all(isinstance(ms, int) and ms >= 0 for _, _, ms in recorded)
