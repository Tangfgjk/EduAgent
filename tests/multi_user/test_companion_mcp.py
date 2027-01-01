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
                "get_strategy_report",
                "get_roundtables",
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
            assert names == [
                "start-learning",
                "resume-learning",
                "review-mistakes",
                "teach-ai",
                "roundtable",
                "micro-classroom",
            ]

            start = await session.get_prompt("start-learning", {"topic": "线性代数"})
            assert "线性代数" in start.messages[0].content.text
            assert "一次确认" in start.messages[0].content.text

            resume = await session.get_prompt("resume-learning", {})
            assert "教学断点" in resume.messages[0].content.text

            review = await session.get_prompt("review-mistakes", {"topic": "Python"})
            assert "Python" in review.messages[0].content.text

            teach = await session.get_prompt("teach-ai", {"concept": "递归"})
            assert "递归" in teach.messages[0].content.text

            rt = await session.get_prompt("roundtable", {"topic": "行列式"})
            assert "行列式" in rt.messages[0].content.text and "席位" in rt.messages[0].content.text

            mc = await session.get_prompt("micro-classroom", {"topic": "特征值"})
            assert "特征值" in mc.messages[0].content.text and "whiteboard" in mc.messages[0].content.text

            await call(session, "list_projects")

    asyncio.run(run())
    assert [item[:2] for item in recorded] == [
        ("prompt:start-learning", "ok"),
        ("prompt:resume-learning", "ok"),
        ("prompt:review-mistakes", "ok"),
        ("prompt:teach-ai", "ok"),
        ("prompt:roundtable", "ok"),
        ("prompt:micro-classroom", "ok"),
        ("list_projects", "ok"),
    ]
    assert all(isinstance(ms, int) and ms >= 0 for _, _, ms in recorded)


def test_plan_a_in_chat_check_rsi_roundtable_and_micro_classroom(tmp_path, monkeypatch):
    monkeypatch.setenv("WENJIN_HOME", str(tmp_path))
    store = LearningStore(tmp_path / "learning")
    server = create_server(store=store)

    async def run():
        async with create_connected_server_and_client_session(server) as session:
            created = await call(session, "create_project", **NEW)
            pid = created["project_id"]
            dash0 = await call(session, "get_learning_dashboard", project_id=pid)
            assert dash0["teaching_strategy"]["template"] == "reason_first"
            kp1 = dash0["objectives"][0]["objective_id"]
            kp2 = dash0["objectives"][1]["objective_id"]

            # 1. RSI strategy exposure + report (0 server LLM)
            exp = await call(
                session,
                "record_strategy_exposure",
                project_id=pid,
                objective_id=kp1,
                template="reason_first",
                quote="请先说说为什么可以把第二个方程代入第一个方程。",
                turn_id="rsi-turn-001",
                enable_trial=True,
                confirmed=True,
            )
            assert exp["recorded"] is True and exp["consent"] is True
            report = await call(session, "get_strategy_report", project_id=pid)
            assert report["consent"] is True and report["exposures_count"] == 1
            assert len(report["available_templates"]) == 5

            # 2. Plan A deterministic choice check: wrong answer -> mistake + BKT
            dash1 = await call(session, "get_learning_dashboard", project_id=pid)
            chk1 = await call(
                session,
                "start_check",
                project_id=pid,
                objective_id=kp1,
                revision=dash1["revision"],
                prompt="若 x + y = 7 且 x = 3，则 y 等于多少？",
                question_type="choice",
                options=[
                    {"label": "A", "body": "3"},
                    {"label": "B", "body": "4"},
                    {"label": "C", "body": "10"},
                ],
                expected_answer="B",
                explanation="代入 x = 3 得 3 + y = 7，所以 y = 4。",
                request_id="chk-choice-001",
                confirmed=True,
            )
            assert chk1["pending"] is True and chk1["ready_for_answer"] is True
            assert "expected_answer" not in chk1
            # Anti-leak during pending check
            assert (await call(session, "get_mistakes", project_id=pid))["pending"] is True

            sub1 = await call(
                session,
                "submit_check",
                project_id=pid,
                question_id=chk1["question_id"],
                student_answer="A",
                error_type="application",
                feedback="代入后忘记用 7 减去 3。",
            )
            assert sub1["is_correct"] is False and sub1["grading_method"] == "deterministic"
            assert sub1["mistakes_count"] == 1 and sub1["bkt"]["n"] == 1
            # Idempotent replay on same answer; reject different answer
            replay = await call(
                session,
                "submit_check",
                project_id=pid,
                question_id=chk1["question_id"],
                student_answer="A",
            )
            assert replay["replayed"] is True
            assert (
                await session.call_tool(
                    "submit_check",
                    {
                        "project_id": pid,
                        "question_id": chk1["question_id"],
                        "student_answer": "B",
                    },
                )
            ).isError

            # 3. Duplicate prompt rejected
            assert (
                await session.call_tool(
                    "start_check",
                    {
                        "project_id": pid,
                        "objective_id": kp1,
                        "revision": sub1["revision"],
                        "prompt": "若 x + y = 7 且 x = 3，则 y 等于多少？",
                        "question_type": "short",
                        "expected_answer": "4",
                        "request_id": "chk-dup-001",
                        "confirmed": True,
                    },
                )
            ).isError

            # 4. Assisted short answer enforces independent=False and does NOT advance phase
            chk2 = await call(
                session,
                "start_check",
                project_id=pid,
                objective_id=kp1,
                revision=sub1["revision"],
                prompt="若 y = 2x 且 x + y = 9，求 x。",
                question_type="short",
                expected_answer="3",
                request_id="chk-short-assisted",
                confirmed=True,
            )
            sub2 = await call(
                session,
                "submit_check",
                project_id=pid,
                question_id=chk2["question_id"],
                student_answer="3",
                hints_used=1,
            )
            assert sub2["is_correct"] is True and sub2["independent"] is False
            assert sub2["phase"] == "initial"

            # 5. Independent deterministic correct answer advances check_cycles to review
            chk3 = await call(
                session,
                "start_check",
                project_id=pid,
                objective_id=kp1,
                revision=sub2["revision"],
                prompt="若 x = y + 2 且 x + y = 12，求 y。",
                question_type="short",
                expected_answer="5",
                request_id="chk-short-indep",
                confirmed=True,
            )
            sub3 = await call(
                session,
                "submit_check",
                project_id=pid,
                question_id=chk3["question_id"],
                student_answer="5",
                hints_used=0,
            )
            assert sub3["is_correct"] is True and sub3["independent"] is True
            assert sub3["phase"] == "review" and sub3["due_at"]

            # 6. Open question with host structured judgment on kp2 + abandon_check safety valve
            chk4 = await call(
                session,
                "start_check",
                project_id=pid,
                objective_id=kp2,
                revision=sub3["revision"],
                prompt="请用自己的话解释消元法何时比代入法更省步骤，并举一个例子。",
                question_type="open",
                expected_answer="当同一未知数系数相等或互为相反数时可直接加减消元。",
                request_id="chk-open-001",
                confirmed=True,
            )
            # Open question without host_result is rejected
            assert (
                await session.call_tool(
                    "submit_check",
                    {
                        "project_id": pid,
                        "question_id": chk4["question_id"],
                        "student_answer": "系数一样的时候可以直接相减消掉。",
                    },
                )
            ).isError
            sub4 = await call(
                session,
                "submit_check",
                project_id=pid,
                question_id=chk4["question_id"],
                student_answer="系数一样的时候可以直接相减消掉。",
                host_result="partial",
                error_type="deviation",
                feedback="说出了核心条件，但还没举具体例子。",
            )
            assert sub4["result"] == "partial" and sub4["grading_method"] == "semantic"

            chk5 = await call(
                session,
                "start_check",
                project_id=pid,
                objective_id=kp2,
                revision=sub4["revision"],
                prompt="已知 2x + 3y = 13 与 2x - y = 5，求 y。",
                question_type="short",
                expected_answer="2",
                request_id="chk-abandon-001",
                confirmed=True,
            )
            abandoned = await call(
                session,
                "abandon_check",
                project_id=pid,
                revision=chk5["revision"],
                confirmed=True,
            )
            assert abandoned["abandoned"] is True
            evidence_before_extras = len(store.load(pid).learning_evidence)

            # 7. Lightweight roundtable (strictly isolated from mastery evidence)
            assert (
                await session.call_tool(
                    "save_roundtable",
                    {
                        "project_id": pid,
                        "revision": abandoned["revision"],
                        "objective_id": kp2,
                        "request_id": "rt-bad-seats",
                        "topic_question": "代入法与消元法边界",
                        "seats": ["example", "example"],
                        "consensus": "重复席位应被拒绝",
                        "confirmed": True,
                    },
                )
            ).isError
            rt = await call(
                session,
                "save_roundtable",
                project_id=pid,
                revision=abandoned["revision"],
                objective_id=kp2,
                request_id="rt-save-001",
                topic_question="什么时候优先消元而不是代入？",
                seats=["example", "skeptic", "boundary"],
                consensus="系数对齐或易倍增时优先消元，单系数为 1 时代入更直接。",
                disagreements="分数系数场景下两者计算量各有取舍。",
                learner_points=["我觉得把符号先统一就不容易算错"],
                follow_up_questions=["如果两个方程都没有系数为 1 的项怎么选？"],
                confirmed=True,
            )
            assert rt["saved"] is True
            # Idempotent replay
            assert (
                await call(
                    session,
                    "save_roundtable",
                    project_id=pid,
                    revision=abandoned["revision"],
                    objective_id=kp2,
                    request_id="rt-save-001",
                    topic_question="什么时候优先消元而不是代入？",
                    seats=["example", "skeptic", "boundary"],
                    consensus="系数对齐或易倍增时优先消元，单系数为 1 时代入更直接。",
                    disagreements="分数系数场景下两者计算量各有取舍。",
                    learner_points=["我觉得把符号先统一就不容易算错"],
                    follow_up_questions=["如果两个方程都没有系数为 1 的项怎么选？"],
                    confirmed=True,
                )
            )["roundtable_id"] == rt["roundtable_id"]
            rts = await call(session, "get_roundtables", project_id=pid)
            assert rts["total"] == 1 and len(rts["seats"]) == 4

            # 8. Conversational micro-classroom (requires slide + whiteboard + quiz; non-mastery)
            assert (
                await session.call_tool(
                    "save_classroom_plan",
                    {
                        "project_id": pid,
                        "revision": rt["revision"],
                        "objective_id": kp2,
                        "request_id": "mc-bad-001",
                        "title": "缺少随堂测的大纲",
                        "sections": [
                            {"title": "概念", "kind": "slide", "goal": "讲概念"},
                            {"title": "推导", "kind": "whiteboard", "goal": "推导"},
                            {"title": "再讲", "kind": "slide", "goal": "再讲"},
                        ],
                        "confirmed": True,
                    },
                )
            ).isError
            mc = await call(
                session,
                "save_classroom_plan",
                project_id=pid,
                revision=rt["revision"],
                objective_id=kp2,
                request_id="mc-good-001",
                title="加减消元法三步微课",
                sections=[
                    {"title": "为什么能消元", "kind": "slide", "goal": "直观理解等式加减"},
                    {"title": "白板分步推导", "kind": "whiteboard", "goal": "对齐系数并消去未知数"},
                    {"title": "随堂小测", "kind": "quiz", "goal": "检验符号处理"},
                ],
                confirmed=True,
            )
            assert mc["total"] == 3 and mc["current_index"] == 0
            p0 = await call(
                session,
                "update_classroom_progress",
                project_id=pid,
                revision=mc["revision"],
                classroom_id=mc["classroom_id"],
                completed_index=0,
                confirmed=True,
            )
            assert p0["viewed"] == 1 and p0["next_index"] == 1 and not p0["complete"]
            p1 = await call(
                session,
                "update_classroom_progress",
                project_id=pid,
                revision=p0["revision"],
                classroom_id=mc["classroom_id"],
                completed_index=1,
                confirmed=True,
            )
            p2 = await call(
                session,
                "update_classroom_progress",
                project_id=pid,
                revision=p1["revision"],
                classroom_id=mc["classroom_id"],
                completed_index=2,
                quiz_response="两式相加消掉 y 得 4x = 12",
                quiz_understood=True,
                confirmed=True,
            )
            assert p2["complete"] is True and p2["viewed"] == 3

            # Verify roundtable & micro-classroom NEVER forged mastery evidence
            assert len(store.load(pid).learning_evidence) == evidence_before_extras
            dash_final = await call(session, "get_learning_dashboard", project_id=pid)
            assert dash_final["roundtables_count"] == 1
            assert dash_final["active_classrooms"][0]["complete"] is True

    asyncio.run(run())
