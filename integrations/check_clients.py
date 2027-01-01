"""Offline WorkBuddy Connector acceptance: two stdio MCP peers and local Qwen.

Exercises the WorkBuddy Connector bundled SKILL.md through the MCP SDK against
local Qwen without touching cloud models or the user's real learning library.
"""

import argparse
import asyncio
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile

import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from integrations.build_workbuddy_connector import render_workbuddy_skill
from integrations.local_qwen import ALIAS, ROOT, local_server

QUESTION = "继续我上次的 Python 学习项目，看看我现在的进度、薄弱点和下一步该做什么。"


def prepare(home: Path, snapshot: bool) -> str:
    os.environ["WENJIN_HOME"] = str(home)
    from wenjin.learning.companion import CreateProject, ListProjects
    from wenjin.learning.storage import LearningStore

    folder = home / "learning"
    folder.mkdir(parents=True)
    if snapshot:
        source = Path.home() / ".wenjin/companion/learning/mastery.sqlite3"
        src = sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)
        dst = sqlite3.connect(folder / source.name)
        try:
            src.backup(dst)
        finally:
            src.close()
            dst.close()
    store = LearningStore(folder)
    if not snapshot:
        for name, objective in (("Python 基础语法学习项目", "变量"), ("数学", "代数")):
            CreateProject(
                name=name,
                goal="独立应用",
                objectives=[objective],
                confirmed=True,
                request_id="qa-project-" + str(len(name)),
            ).run(store)
    matches = [r for r in ListProjects().run(store)["projects"] if "python" in r["name"].lower()]
    assert len(matches) == 1, "Need one Python project in the first page"
    return matches[0]["project_id"]


async def route(label: str, tools: dict, call, pid: str, *, checkpoint: str | None = None):
    _, skill = render_workbuddy_skill()
    messages = [dict(role="system", content=skill), dict(role="user", content=QUESTION)]
    functions = [
        dict(
            type="function",
            function=dict(name=name, description=t["description"], parameters=t["inputSchema"]),
        )
        for name, t in tools.items()
    ]
    port = int(os.environ["WENJIN_TUTOR_PORT"])
    headers = {"Authorization": "Bearer " + os.environ["WENJIN_TUTOR_SESSION_KEY"]}
    async with httpx.AsyncClient(
        base_url=f"http://127.0.0.1:{port}", headers=headers, timeout=90, trust_env=False
    ) as local:
        expected_calls = ["list_projects", "get_learning_dashboard"]
        if checkpoint:
            expected_calls.append("get_learning_session")
        for expected in expected_calls:
            reply = await local.post(
                "/v1/chat/completions",
                json=dict(
                    model=ALIAS,
                    temperature=0,
                    messages=messages,
                    tools=functions,
                    max_tokens=1024,
                    chat_template_kwargs={"enable_thinking": False},
                ),
            )
            reply.raise_for_status()
            message = reply.json()["choices"][0]["message"]
            calls = message.get("tool_calls") or []
            finish = reply.json()["choices"][0].get("finish_reason")
            assert len(calls) == 1, f"{label}: expected {expected}, got {len(calls)} ({finish})"
            tool = calls[0]["function"]
            print(label, "Qwen selected", tool["name"], flush=True)
            assert tool["name"] == expected
            arguments = json.loads(tool["arguments"])
            if expected != "list_projects":
                assert arguments["project_id"] == pid
            data = await call(tool["name"], arguments)
            if expected == "get_learning_dashboard":
                dashboard = data
                if checkpoint:
                    assert arguments.get("intent") == "resume", arguments.get("intent")
                    assert data["next"]["action"] == "resume_session"
                    assert data["next_objective_id"] == checkpoint
            if expected == "get_learning_session":
                restored = data["sessions"][0]
                assert restored["objective_id"] == checkpoint and restored["hints_given"] == 2
                assert restored["unresolved_question"] == "变量重新赋值后原值还在吗？"
                assert data["revision"] == dashboard["revision"]
            messages.extend(
                [
                    message,
                    dict(
                        role="tool",
                        tool_call_id=calls[0]["id"],
                        content=json.dumps(data, ensure_ascii=False),
                    ),
                ]
            )
    assert data["project_id"] == pid and data["space"] == "local"
    return dashboard


@asynccontextmanager
async def page(link: dict):
    origin, token = link["workspace_url"].split("/#")
    async with httpx.AsyncClient(
        base_url=origin,
        headers={"Origin": origin, "Authorization": "Bearer " + token},
        trust_env=False,
        timeout=60,
    ) as client:

        async def post(path, **body):
            r = await client.post("/" + path, json=body)
            r.raise_for_status()
            return r.json()

        client.headers["Authorization"] = "Bearer " + (await post("session"))["session"]
        yield post


@asynccontextmanager
async def mcp_peer(root: Path, args: list[str]):
    params = StdioServerParameters(command=sys.executable, args=args, cwd=root)
    async with stdio_client(params) as streams, ClientSession(*streams) as peer:
        await peer.initialize()
        catalog = {t.name: t.model_dump(by_alias=True) for t in (await peer.list_tools()).tools}

        async def run(name: str, arguments: dict):
            result = await peer.call_tool(name, arguments)
            assert not result.isError, name
            return result.structuredContent

        yield catalog, run


async def verify(root: Path, home: Path, pid: str) -> None:
    args = ["-I", str(ROOT / "integrations/run_mcp.py"), "--home", str(home)]
    from wenjin.learning.companion import OPERATIONS

    expected_tools = set(OPERATIONS) | {"open_workspace", "open_learning_session"}

    async with mcp_peer(root, args) as (tools, call):
        assert set(tools) == expected_tools
        print(f"WorkBuddy MCP peer 1: {len(tools)}/{len(tools)}", flush=True)
        with local_server(context_size=16384):
            data = await route("workbuddy-session-1", tools, call, pid)
        assert not data["pending"]
        base = dict(project_id=pid, confirmed=True)
        link = await call("open_learning_session", base)
        async with page(link) as post:
            first = await post("overview")
            assert first["can_start_model"]
            assert (await post("model/start", confirmed=True))["enabled"]
            assert (await post("overview"))["tutor"] == "本地模型"
            assert first["revision"] == data["revision"]
            key = first["next_objective_id"]
            profile = await post(
                "profile",
                confirmed=True,
                revision=first["revision"],
                preferences="先举例再提问",
                prior_knowledge="",
                time_budget="每天15分钟",
            )
            task = await post("tutor", action="open", objective_id=key)
            receipt = await post(
                "bookmark",
                objective_id=key,
                confirmed=True,
                action="save",
                revision=profile["revision"],
            )
        checkpoint = await call(
            "save_learning_session",
            dict(
                **base,
                objective_id=key,
                revision=receipt["revision"],
                request_id="qa-save-session-wb",
                topic_focus="变量赋值",
                unresolved_question="变量重新赋值后原值还在吗？",
                hints_given=2,
                source_client="workbuddy",
            ),
        )

    async with mcp_peer(root, args) as (catalog, run):
        assert set(catalog) == expected_tools
        with local_server(context_size=16384):
            latest = await route("workbuddy-session-2", catalog, run, pid, checkpoint=key)
        assert latest["revision"] == checkpoint["revision"] and latest["saved_bookmarks_count"]
        assert latest["profile"]["preferences"] == "先举例再提问"
        async with page(await run("open_learning_session", base)) as post:
            assert (await post("model/start", confirmed=True))["enabled"]
            resumed = await post(
                "bookmark",
                objective_id=key,
                confirmed=True,
                action="resume",
                revision=latest["revision"],
            )
            assert resumed["history"][0]["content"] in task["reply"]
            assert (await post("overview"))["revision"] == latest["revision"]
        print("PASS: WorkBuddy session, profile, revision and practice restored across processes")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--snapshot", action="store_true", help="test a disposable copy of the local MCP library"
    )
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="wenjin-qa-", ignore_cleanup_errors=True) as folder:
        root = Path(folder)
        home = root / "companion"
        pid = prepare(home, args.snapshot)
        asyncio.run(verify(root, home, pid))
