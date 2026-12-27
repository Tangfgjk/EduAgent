"""End-to-end local project checks, without a paid provider or real learner data."""

import asyncio
from contextlib import asynccontextmanager, contextmanager
import json
from unittest.mock import patch

from aiohttp import web
import httpx
import pytest

from integrations.open_demo import CALLS, PROJECT, SAMPLES, sample_server
from wenjin.learning import semantic_assessment as semantic
from wenjin.learning import workspace_learning as wl
from wenjin.learning import workspace_memory as memory
from wenjin.learning import workspace_open
from wenjin.learning import workspace_quantities as quantities
from wenjin.learning.companion import CreateProject, Diagnosis
from wenjin.learning.storage import LearningStore
from wenjin.learning.workspace_server import OpenLearningSession, OpenWorkspace, Workspace, overview


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setenv("WENJIN_HOME", str(tmp_path))
    monkeypatch.delenv("WENJIN_TUTOR_PORT", raising=False)
    store = LearningStore(tmp_path / "learning")
    pid = CreateProject(
        name="Python 基础语法学习项目",
        goal="独立编写基础 Python 程序",
        objectives=["变量", "条件判断", "循环", "函数"],
        request_id="workspace-demo",
        confirmed=True,
    ).run(store)["project_id"]
    return store, pid


@asynccontextmanager
async def connect(pair, write=True, model_factory=None):
    store, pid = pair
    ws = Workspace(store, model_factory=model_factory)
    try:
        req = (
            OpenLearningSession(project_id=pid, confirmed=True)
            if write
            else OpenWorkspace(project_id=pid)
        )
        url = (await ws.issue(req))["workspace_url"]
        origin, ticket = url.split("/#")
        async with httpx.AsyncClient(
            base_url=origin, headers={"Origin": origin}, trust_env=False
        ) as client:
            r = await client.post("/session", headers={"Authorization": "Bearer " + ticket})
            client.headers["Authorization"] = "Bearer " + r.json()["session"]
            yield client
    finally:
        await ws.close()


def test_live_round_and_receipt(project):
    store, pid = project

    async def run():
        async with connect(project) as c, connect(project, False) as reader:
            before = (await c.post("/overview")).json()
            target = before["objectives"][0]["objective_id"]
            begin = dict(objective_id=target, confirmed=True, revision=before["revision"])
            assert (await reader.post("/check/start", json=begin)).status_code == 403
            assert (await c.post("/check/start", json=begin | {"confirmed": 1})).status_code == 422
            assert (await c.post("/check/start", json=begin | {"revision": 0})).status_code == 409
            assert (
                await c.post("/check/start", json=begin | {"project_id": "other"})
            ).status_code == 422
            assert store.load(pid).version == before["revision"]
            results = await asyncio.gather(*(c.post("/check/start", json=begin) for _ in range(2)))
            assert sorted(r.status_code for r in results) == [200, 409]
            first = next(r.json() for r in results if r.status_code == 200)
            q = first["check"]
            assert set(q) == {"prompt", "question_id", "objective_id"}
            assert (await reader.post("/overview")).json()["check"] == q
            assert (
                await c.post("/tutor", json={"action": "hint", "objective_id": target})
            ).status_code == 409
            answer = store.load(pid).pending_question.expected_answer
            body = dict(
                question_id=q["question_id"],
                revision=first["revision"],
                answer=answer,
                confirmed=True,
            )
            assert (await reader.post("/check/submit", json=body)).status_code == 403
            for invalid in (
                dict(expected_answer=answer),
                dict(confirmed=False),
                dict(answer=""),
                dict(answer="3.0"),
            ):
                assert (await c.post("/check/submit", json=body | invalid)).status_code == 422
            assert (await c.post("/check/submit", json=body | {"revision": 0})).status_code == 409
            receipt = (await c.post("/check/submit", json=body)).json()
            assert receipt["correct"] and receipt["independent"] and receipt["due_at"]
            assert (await c.post("/check/submit", json=body)).json()["replayed"]
            assert (await c.post("/check/submit", json=body | {"answer": "999"})).status_code == 409
            now = (await reader.post("/overview")).json()
            assert not now["pending"] and now["revision"] == receipt["revision"]
            assert now["objectives"][0]["status"] == "waiting"
            assert now["objectives"][0]["independent_successes"] == 1
            assert Diagnosis(project_id=pid, objective_id=target).run(store)["bkt"]["n"] == 1
            assert (
                await c.post("/check/start", json=begin | {"revision": now["revision"]})
            ).status_code == 409
            assert len(store.load(pid).quiz_attempts) == 1

    asyncio.run(run())


@asynccontextmanager
async def mock_subjects(project, monkeypatch):
    store, _ = project
    pid = CreateProject(**PROJECT).run(store)["project_id"]
    app = sample_server()
    runner = web.AppRunner(app)
    await runner.setup()
    try:
        await web.TCPSite(runner, "127.0.0.1", 0).start()
        monkeypatch.setenv("WENJIN_TUTOR_PORT", str(runner.addresses[0][1]))
        async with connect((store, pid)) as c:
            yield c, pid, app[CALLS]
    finally:
        await runner.cleanup()


def test_open_grading_and_revision(project, monkeypatch):
    store, _ = project

    async def run():
        async with mock_subjects(project, monkeypatch) as (c, pid, calls):
            before = (await c.post("/overview")).json()
            point = before["objectives"][0]["objective_id"]

            async def chat(action, text=""):
                r = await c.post("/tutor", json=dict(action=action, objective_id=point, text=text))
                assert r.status_code == 200
                return r.json()["reply"]

            assert "刹车" in await chat("open")
            assert "接触" in await chat("hint")
            sample = SAMPLES["惯性"]
            assert "部分正确" in await chat("say", sample[5])
            assert "观察" in await chat("ask", "能再解释一下吗？")
            assert store.load(pid).version == before["revision"]
            begin = dict(objective_id=point, revision=before["revision"], confirmed=True)
            async with connect((store, pid), False) as reader:
                assert (await reader.post("/check/open", json=begin)).status_code == 403
            r = await c.post("/check/open", json=begin)
            assert r.status_code == 200
            q = r.json()["check"]
            assert q["format"] == "open" and q["prompt"] != sample[0][0]
            assert sample[1] not in r.text and sample[2][0] not in r.text
            body = dict(question_id=q["question_id"], revision=r.json()["revision"], confirmed=True)

            async def submit(answer):
                return await c.post("/check/essay", json=body | {"answer": answer})

            assert (await c.post("/check/submit", json=body | {"answer": "4"})).status_code == 404
            assert (
                await c.post("/check/essay", json=body | {"answer": "hello", "score": 1})
            ).status_code == 422
            for answer in ["模拟断线", "模拟格式错误"]:
                assert (await submit(answer)).status_code == 503
                assert store.load(pid).version == body["revision"]
            for answer in ["模拟低置信", "我不确定"]:
                r = await submit(answer)
                assert r.status_code == 200
                result = r.json()
                assert not result["final"] and result["result"] == "ungraded"
                assert "reference" not in result and not store.load(pid).quiz_attempts
                assert store.load(pid).pending_question.question_id == q["question_id"]
                body["revision"] = result["revision"]
            reply = sample[4][0]
            r = await submit(reply)
            assert r.status_code == 200
            result = r.json()
            assert (
                result["result"] == "correct"
                and result["method"] == "semantic"
                and result["due_at"]
            )
            n = len(calls)
            assert (await submit(reply)).json()["replayed"]
            assert (await submit("wrong")).status_code == 409 and len(calls) == n
            p = store.load(pid)
            assert not p.pending_question and len(p.quiz_attempts) == 1
            assert p.learning_evidence[-1].learner_answer == reply
            assert p.learning_evidence[-1].diagnostic_context.grading_method == "semantic"

    asyncio.run(run())


def test_open_results_across_subjects(project, monkeypatch):
    store, _ = project

    async def run():
        async with mock_subjects(project, monkeypatch) as (c, pid, calls):
            for row, expected in zip(
                overview(store, pid)["objectives"],
                ["partial", "incorrect", "correct", "correct", "correct"],
                strict=True,
            ):
                point = row["objective_id"]
                sample = SAMPLES[row["objective_name"]]
                r = await c.post(
                    "/check/open",
                    json=dict(objective_id=point, revision=store.load(pid).version, confirmed=True),
                )
                assert r.status_code == 200
                answer = {"correct": sample[4][0], "partial": sample[5], "incorrect": sample[6]}[
                    expected
                ]
                result = await c.post(
                    "/check/essay",
                    json=dict(
                        question_id=r.json()["check"]["question_id"],
                        answer=answer,
                        revision=r.json()["revision"],
                        confirmed=True,
                    ),
                )
                assert result.status_code == 200
                assert result.json()["result"] == expected
                assert bool(result.json()["due_at"]) == (expected == "correct")
                p = store.load(pid)
                assert p.learning_evidence[-1].result == expected and not p.pending_question

    asyncio.run(run())


def test_bookmark_profile_restart_and_readonly(project, monkeypatch):
    store, other = project

    async def run():
        async with mock_subjects(project, monkeypatch) as (client, pid, _):
            start = (await client.post("/overview")).json()
            objective = start["objectives"][1]["objective_id"]
            profile = dict(
                revision=start["revision"],
                prior_knowledge="有一点基础",
                preferences="逐步讲解",
                time_budget="20分钟",
                confirmed=True,
            )
            assert (
                await client.post("/profile", json=profile | {"confirmed": False})
            ).status_code == 422
            revision = (await client.post("/profile", json=profile)).json()["revision"]
            assert (await client.post("/profile", json=profile)).status_code == 409
            base = dict(objective_id=objective, revision=revision, confirmed=True)
            save = base | dict(action="save")
            assert (await client.post("/bookmark", json=save)).status_code == 409
            practice = (
                await client.post("/tutor", json=dict(action="open", objective_id=objective))
            ).json()
            assert (await client.post("/bookmark", json=save | dict(history=[]))).status_code == 422
            receipt = (await client.post("/bookmark", json=save)).json()
            assert (await client.post("/bookmark", json=save)).status_code == 409
            assert not store.load(pid).quiz_attempts
            assert not store.practice_bookmarks(other)
            async with connect((store, pid), False) as reader:
                public = (await reader.post("/overview")).json()
                assert "profile" not in public and not public["objectives"][1]["saved"]
                assert (await reader.post("/mistakes")).status_code == 403
                for route, body in (("profile", profile), ("bookmark", save)):
                    assert (await reader.post("/" + route, json=body)).status_code == 403
        async with connect((LearningStore(store.db_path.parent), pid)) as fresh:
            current = (await fresh.post("/overview")).json()
            assert (
                current["next"]["action"] == "resume" and current["next_objective_id"] == objective
            )
            assert current["profile"]["preferences"] == "逐步讲解"
            req = base | dict(revision=receipt["revision"], action="resume")
            result = await fresh.post("/bookmark", json=req)
            assert result.json()["history"][0]["content"] in practice["reply"]
            assert "reference" not in result.text and "expected_answer" not in result.text
            assert (
                await fresh.post("/bookmark", json=req | {"action": "forget"})
            ).status_code == 200
            assert not store.practice_bookmarks(pid)

    asyncio.run(run())


def test_saved_practice_expires_on_scope_change_and_reset(project, monkeypatch):
    from wenjin.learning.service import LearningService

    store, _ = project

    async def run():
        async with mock_subjects(project, monkeypatch) as (client, pid, _):
            data = (await client.post("/overview")).json()
            key = data["objectives"][0]["objective_id"]
            assert (
                await client.post("/tutor", json=dict(action="open", objective_id=key))
            ).status_code == 200
            req = dict(objective_id=key, confirmed=True, revision=data["revision"], action="save")
            assert (await client.post("/bookmark", json=req)).status_code == 200
            assert key in store.practice_bookmarks(pid)

            def update(tx):
                tx.progress.material_revision += 1
                tx.touch()

            p, _ = store.mutate(pid, update)
            req.update(revision=p.version, action="resume")
            assert (await client.post("/bookmark", json=req)).status_code == 404
            assert (
                await client.post("/bookmark", json=req | dict(action="save"))
            ).status_code == 409
            LearningService(store).reset_path(pid)
            assert not store.practice_bookmarks(pid)

    asyncio.run(run())


def test_local_model_requires_confirmed_writable_workspace(project, monkeypatch):
    events = []

    @contextmanager
    def factory():
        events.append("start")
        monkeypatch.setenv("WENJIN_TUTOR_PORT", "8181")
        try:
            yield
        finally:
            events.append("stop")
            monkeypatch.delenv("WENJIN_TUTOR_PORT")

    async def run():
        async with connect(project, False, factory) as reader:
            assert not (await reader.post("/overview")).json()["can_start_model"]
            assert (await reader.post("/model/start", json={"confirmed": True})).status_code == 403
        async with connect(project, True, factory) as writer:
            assert (await writer.post("/overview")).json()["can_start_model"]
            for value in (False, 1, "true"):
                assert (
                    await writer.post("/model/start", json={"confirmed": value})
                ).status_code == 422
            assert not events
            for _ in range(2):
                assert (
                    await writer.post("/model/start", json={"confirmed": True})
                ).status_code == 200
            assert not (await writer.post("/overview")).json()["can_start_model"]
            assert events == ["start"]
        assert events == ["start", "stop"]

    asyncio.run(run())


def test_choose_library_never_merges_or_silently_switches(tmp_path):
    from argparse import Namespace

    from integrations.local_qwen import choose_library

    def choose(answer):
        args = Namespace(choose=True, study=False, workspace=None)
        return choose_library(tmp_path, args, lambda _: answer), args.workspace

    assert choose("1") == (tmp_path / "study", None)
    shared = tmp_path / "companion/learning"
    shared.mkdir(parents=True)
    (shared / "mastery.sqlite3").touch()
    assert choose("1") == (tmp_path / "companion", "auto")
    assert choose("2") == (tmp_path / "study", None)
    with pytest.raises(SystemExit):
        choose("")
    assert not (tmp_path / "study").exists()


def test_study_launcher_reopens_the_same_project(tmp_path, monkeypatch):
    from argparse import Namespace

    from integrations import local_qwen
    from wenjin.learning import workspace_server

    ids = []
    monkeypatch.setenv("WENJIN_HOME", str(tmp_path))

    async def capture(store, pid, browser, allow_checks):
        assert allow_checks
        if not ids:
            memory.Profile(
                revision=store.load(pid).version,
                preferences="偏好图示",
                time_budget="",
                prior_knowledge="",
                confirmed=True,
            ).apply(store, pid)
        else:
            assert store.load(pid).learner_profile.preferences == "偏好图示"
        ids.append(pid)

    monkeypatch.setattr(workspace_server, "launch", capture)
    for _ in range(2):
        asyncio.run(
            local_qwen.workspace(
                tmp_path, Namespace(study=True, workspace=None, test=False, browser=False)
            )
        )
    assert ids[0] == ids[1]


def test_pending_and_mistake_cycle(project):
    store, pid = project

    async def run():
        async with connect(project) as client:
            first = (await client.post("/overview")).json()
            objective = first["objectives"][1]["objective_id"]
            base = dict(objective_id=objective, confirmed=True)
            revision = first["revision"]
            for i in range(2):
                start = (
                    await client.post("/check/start", json=base | dict(revision=revision))
                ).json()
                q = start["check"]
                rev = start["revision"]
                assert (await client.post("/mistakes")).status_code == 409
                assert (
                    await client.post("/bookmark", json=base | dict(revision=rev, action="resume"))
                ).status_code == 409
                assert (
                    await client.post(
                        "/profile",
                        json=dict(
                            revision=rev,
                            preferences="",
                            prior_knowledge="",
                            time_budget="",
                            confirmed=True,
                        ),
                    )
                ).status_code == 409
                current = (await client.post("/overview")).json()
                assert current["next"]["action"] == "pending"
                answer = "999" if i == 0 else store.load(pid).pending_question.expected_answer
                result = (
                    await client.post(
                        "/check/submit",
                        json=dict(
                            question_id=q["question_id"],
                            revision=rev,
                            confirmed=True,
                            answer=answer,
                        ),
                    )
                ).json()
                revision = result["revision"]
                cards = (await client.post("/mistakes")).json()["cards"]
                current = (await client.post("/overview")).json()
                if i == 0:
                    assert len(cards) == 1 and cards[0]["answer"] == "999"
                    assert (
                        current["next"]["action"] == "mistake"
                        and current["next_objective_id"] == objective
                    )
                else:
                    assert not cards and current["next_objective_id"] != objective
                    row = current["objectives"][1]
                    assert row["independent_correct"] == 1 and row["independent_n"] == 2
                    assert row["status"] == "waiting"
                    with patch("time.time", return_value=row["due_at"] + 1):
                        due = overview(store, pid, writable=True)
                    assert (
                        due["next"]["action"] == "review" and due["next_objective_id"] == objective
                    )

    asyncio.run(run())


def test_assistance_does_not_clear_mistake(monkeypatch):
    items = [
        dict(result="partial", at=1, independent=True, session_id="a", turn_id="1"),
        dict(result="correct", at=2, independent=False, session_id="b", turn_id="2"),
    ]
    monkeypatch.setattr(memory.check_cycles, "state_for", lambda *a, **k: {"evidence": items})
    assert memory.mistakes(None, None) == items[:1]
    items.append(dict(result="correct", at=3, independent=True, session_id="c", turn_id="3"))
    assert not memory.mistakes(None, None)


def test_retry_and_reopen(project):
    store, pid = project
    for row in overview(store, pid)["objectives"]:

        def start():
            return wl.begin(
                store,
                pid,
                wl.Begin(
                    objective_id=row["objective_id"],
                    confirmed=True,
                    revision=store.load(pid).version,
                ),
            )

        first = start()
        result = wl.submit(
            store,
            pid,
            wl.Submit(
                question_id=first["check"]["question_id"],
                confirmed=True,
                revision=first["revision"],
                answer="999",
            ),
        )
        assert not result["correct"] and not result["due_at"]
        second = start()
        assert second["check"]["prompt"] != first["check"]["prompt"]
        p = store.load(pid)
        result = wl.submit(
            store,
            pid,
            wl.Submit(
                question_id=p.pending_question.question_id,
                confirmed=True,
                revision=p.version,
                answer=p.pending_question.expected_answer,
            ),
        )
        assert result["correct"] and result["due_at"]
    assert len(store.load(pid).quiz_attempts) == 8


def test_tutor_and_local_model(project, monkeypatch):
    store, pid = project

    async def run():
        requests = []

        async def mock(req):
            requests.append(await req.json())
            return web.json_response({"choices": [{"message": {"content": "先观察赋值的顺序。"}}]})

        app = web.Application()
        app.router.add_post("/v1/chat/completions", mock)
        runner = web.AppRunner(app)
        await runner.setup()
        await web.TCPSite(runner, "127.0.0.1", 0).start()
        try:
            async with connect(project) as c:
                data = (await c.post("/overview")).json()
                target = data["objectives"][0]["objective_id"]

                async def send(action, text=""):
                    r = await c.post(
                        "/tutor", json={"objective_id": target, "action": action, "text": text}
                    )
                    assert r.status_code == 200
                    return r.json()["reply"]

                first = await send("new")
                assert await send("new") != first
                assert "差一点" in await send("say", "999")
                assert "答案" in await send("explain")
                monkeypatch.setenv("WENJIN_TUTOR_PORT", str(runner.addresses[0][1]))
                assert "顺序" in await send("say", "我不明白赋值")
                assert "顺序" in await send("say", "能再讲一下吗")
                assert requests[-1]["messages"][-2]["content"] == "先观察赋值的顺序。"
                assert "expected_answer" not in str(requests)
                assert store.load(pid).version == data["revision"]
        finally:
            await runner.cleanup()

    asyncio.run(run())


def test_private_qwen_grading(monkeypatch):
    monkeypatch.setenv("WENJIN_TUTOR_PROFILE", "qwen-local")
    monkeypatch.setenv("WENJIN_TUTOR_PORT", "18243")
    monkeypatch.setenv("WENJIN_TUTOR_SESSION_KEY", "temporary-key")
    item = dict(
        question_id="wcheck_long_id",
        prompt="说明结果和依据",
        answer="我的答案",
        explanation="评分依据",
        expected_answer="参考答案",
        evidence_kind="explanation",
    )
    row = dict(question_id="Q1", result="correct", feedback="说明完整", confidence=0.95)

    async def post(client, url, *, headers, json):
        assert url == "http://127.0.0.1:18243/v1/chat/completions"
        assert headers == {"Authorization": "Bearer temporary-key"}
        assert json["temperature"] == 0
        assert json["response_format"] == {"type": "json_object"}
        payload = json["messages"][1]["content"]
        assert "wcheck_long_id" not in payload and "我的答案" in payload
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={"choices": [{"message": {"content": encode({"verdicts": [row]})}}]},
        )

    encode = json.dumps
    monkeypatch.setattr(httpx.AsyncClient, "post", post)

    def judge():
        return asyncio.run(semantic.judge_answers(workspace_open.LOCAL, [item]))[
            item["question_id"]
        ].receipt()

    assert judge()["result"] == "correct"
    row["confidence"] = 0.79
    assert not judge()["final"]
    row["question_id"] = "Q2"
    with pytest.raises(semantic.AssessmentUnavailable):
        judge()
    monkeypatch.setenv("WENJIN_TUTOR_PORT", "443/other")
    with pytest.raises(semantic.AssessmentUnavailable):
        judge()


def test_local_single_hint(monkeypatch):
    async def reply(*args, **kwargs):
        return "需要先观察什么？比如这里应当先赋值。"

    monkeypatch.setenv("WENJIN_TUTOR_PROFILE", "qwen-local")
    monkeypatch.setattr(workspace_open, "complete", reply)
    assert asyncio.run(wl.local_model("赋值", 1, [], "请只给一步提示。")) == "需要先观察什么？"
    assert "先赋值" in asyncio.run(wl.local_model("赋值", 1, [], "请完整讲解。"))


def test_model_supplies_scenarios_not_arithmetic():
    def draft(topic, names, values, formal=False):
        async def scenario(instruction, payload, *, creative):
            assert creative
            return dict(names=names, values=values)

        return asyncio.run(
            quantities.numeric_draft(
                dict(objective=topic, formal=formal, ability="application"), scenario
            )
        )

    ref = draft(quantities.STATS, ["客流量"], [5, 7, 9, 4], True)["reference"]
    assert "6.25" in ref and "中位数为 6。" in ref
    ref = draft(quantities.STATS, ["客流量"], [2, 3, 4, 5, 106])["reference"]
    assert "24。" in ref and "中位数为 4。" in ref
    names = ["家教", "翻译", "配送"]
    assert "120 元" in draft(quantities.COST, names, [200, 120, 75])["reference"]
    assert "200 元" in draft(quantities.COST, names, [200, 120, 75], True)["reference"]
    for bad in ([120, 120, 7], [0, 2, 1], ["10", 1, 2], [1, 3]):
        with pytest.raises(ValueError):
            draft(quantities.COST, names, bad)
