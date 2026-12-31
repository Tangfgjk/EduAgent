"""Offline desktop acceptance: real Codex app-server, stdio peer and local Qwen.

The WorkBuddy Skill is exercised through the SDK, not its cloud model.
A user's library is never passed to either child. Optional read-only snapshot.
"""

import argparse
import asyncio
from contextlib import asynccontextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading

import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from integrations.build_skills import packages
from integrations.local_qwen import ALIAS, ROOT, local_server

QUESTION = "继续我上次的 Python 学习项目，看看我现在的进度、薄弱点和下一步该做什么。"


def find_codex_binary() -> str:
    explicit = os.environ.get("WENJIN_TEST_CODEX")
    if explicit:
        return explicit
    direct = shutil.which("codex.exe")
    if direct:
        return direct
    for wrapper in (shutil.which("codex.cmd"), shutil.which("codex.ps1"), shutil.which("codex")):
        if not wrapper:
            continue
        base = Path(wrapper).resolve().parent
        for candidate in base.glob(
            "node_modules/@openai/codex/node_modules/@openai/codex-*/vendor/*/bin/codex*"
        ):
            if candidate.is_file():
                return str(candidate)
    return "codex"


def flatten_namespace_request(payload: dict) -> tuple[dict, dict[str, tuple[str, str]]]:
    """Flatten Codex Responses API `namespace` tools for llama.cpp compatibility."""
    mapping: dict[str, tuple[str, str]] = {}
    new_tools = []
    for tool in payload.get("tools", []):
        if tool.get("type") == "namespace" and isinstance(tool.get("tools"), list):
            ns = tool["name"]
            for inner in tool["tools"]:
                if inner.get("type") == "function":
                    flat_name = f"{ns}__{inner['name']}"
                    mapping[flat_name] = (ns, inner["name"])
                    new_tools.append({**inner, "name": flat_name})
        else:
            new_tools.append(tool)
    new_input = []
    for item in payload.get("input", []):
        if isinstance(item, dict) and item.get("type") == "function_call" and item.get("namespace"):
            flat = f"{item['namespace']}__{item['name']}"
            item = {k: v for k, v in item.items() if k != "namespace"}
            item["name"] = flat
        new_input.append(item)
    return {**payload, "tools": new_tools, "input": new_input}, mapping


def restore_namespace_event(line: str, mapping: dict[str, tuple[str, str]]) -> str:
    """Restore Responses `namespace` + `name` on streamed `function_call` events."""
    if not line.startswith("data: "):
        return line
    raw = line[6:].strip()
    if not raw or raw == "[DONE]":
        return line
    try:
        ev = json.loads(raw)
    except json.JSONDecodeError:
        return line

    def fix_item(obj):
        if isinstance(obj, dict) and obj.get("type") == "function_call":
            name = obj.get("name", "")
            if name in mapping:
                ns, orig = mapping[name]
                obj["name"] = orig
                obj["namespace"] = ns
        return obj

    if isinstance(ev.get("item"), dict):
        fix_item(ev["item"])
    if isinstance(ev.get("response"), dict) and isinstance(ev["response"].get("output"), list):
        for out_item in ev["response"]["output"]:
            fix_item(out_item)
    return "data: " + json.dumps(ev, ensure_ascii=False)


def prepare(home, snapshot):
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


@asynccontextmanager
async def codex(root, args):
    home = root / "codex"
    home.mkdir()
    (home / "config.toml").write_text(
        'model_provider="offline"\n[model_providers.offline]\nname="offline"\n'
        'base_url="http://127.0.0.1:1/v1"\nwire_api="responses"\n[mcp_servers.wenjin]\n'
        + "command="
        + json.dumps(sys.executable)
        + "\nargs="
        + json.dumps(args)
        + "\n",
        encoding="utf8",
    )
    env = {k: v for k, v in os.environ.items() if not k.startswith(("OPENAI_", "CODEX_"))}
    env["CODEX_HOME"] = str(home)
    env["GIT_ALLOW_PROTOCOL"] = "file"
    proc = await asyncio.create_subprocess_exec(
        find_codex_binary(),
        "app-server",
        cwd=home,
        env=env,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        limit=2**22,
    )
    seq = 0

    async def rpc(method, **params):
        nonlocal seq
        seq += 1
        data = dict(method=method, params=params)
        if method != "initialized":
            data["id"] = seq
        proc.stdin.write((json.dumps(data) + "\n").encode())
        await proc.stdin.drain()
        if "id" in data:
            while True:
                line = await asyncio.wait_for(proc.stdout.readline(), 30)
                if not line:
                    raise RuntimeError("app-server closed")
                obj = json.loads(line)
                if obj.get("id") == seq:
                    assert "error" not in obj, obj.get("error")
                    return obj["result"]

    try:
        await rpc(
            "initialize",
            clientInfo=dict(name="wenjin_qa", version="1.0"),
            capabilities=dict(experimentalApi=True),
        )
        await rpc("initialized")
        await rpc("config/mcpServer/reload")
        servers = await rpc("mcpServerStatus/list")
        tools = next(s["tools"] for s in servers["data"] if s["name"] == "wenjin")
        thread = (await rpc("thread/start", ephemeral=True, cwd=str(home)))["thread"]["id"]

        async def call(name, arguments):
            result = await rpc(
                "mcpServer/tool/call",
                threadId=thread,
                server="wenjin",
                tool=name,
                arguments=arguments,
            )
            assert not result.get("isError"), name
            return result["structuredContent"]

        yield tools, call
    finally:
        proc.stdin.close()
        try:
            await asyncio.wait_for(proc.wait(), 6)
        except TimeoutError:
            proc.kill()
            await proc.wait()


async def route(platform, tools, call, pid, *, checkpoint=None):
    skill = packages()[1][platform]["SKILL.md"]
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
            assert len(calls) == 1, f"{platform}: expected {expected}, got {len(calls)} ({finish})"
            tool = calls[0]["function"]
            print(platform, "Qwen selected", tool["name"], flush=True)
            # Only execute verified reads. The model receives the entire catalog.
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
async def page(link):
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


async def verify(root, home, pid):
    args = ["-I", str(ROOT / "integrations/run_mcp.py"), "--home", str(home)]
    from wenjin.learning.companion import OPERATIONS

    async with codex(root, args) as (tools, call):
        assert set(tools) == set(OPERATIONS) | {"open_workspace", "open_learning_session"}
        print(f"Codex app-server: {len(tools)}/{len(tools)}", flush=True)
        with local_server():
            data = await route("codex", tools, call, pid)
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
                request_id="qa-save-session-433",
                topic_focus="变量赋值",
                unresolved_question="变量重新赋值后原值还在吗？",
                hints_given=2,
                source_client="codex",
            ),
        )
    params = StdioServerParameters(command=sys.executable, args=args, cwd=root)
    async with stdio_client(params) as streams, ClientSession(*streams) as peer:
        await peer.initialize()
        catalog = {t.name: t.model_dump(by_alias=True) for t in (await peer.list_tools()).tools}
        assert set(catalog) == set(tools)

        async def run(name, arguments):
            result = await peer.call_tool(name, arguments)
            assert not result.isError, name
            return result.structuredContent

        with local_server(context_size=16384):
            latest = await route("workbuddy", catalog, run, pid, checkpoint=key)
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
        print("PASS: same project, profile, revision and practice restored across processes")


def verify_codex_exec(root: Path, home: Path, pid: str, *, expect_session=False) -> list[str]:
    """Run real `codex exec` against local Qwen through a Responses namespace adapter."""
    codex_home = root / "codex-exec"
    codex_home.mkdir()
    cwd = root / "cwd"
    cwd.mkdir()
    policy = codex_home / "policy.md"
    policy.write_text(packages()[1]["codex"]["SKILL.md"], encoding="utf-8")
    context_size = 16384
    with local_server(context_size=context_size):
        port = os.environ["WENJIN_TUTOR_PORT"]
        env = {k: v for k, v in os.environ.items() if not k.startswith(("OPENAI_", "CODEX_"))}
        env.update(
            CODEX_HOME=str(codex_home), NO_PROXY="127.0.0.1,localhost", GIT_ALLOW_PROTOCOL="file"
        )

        class Adapter(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body_bytes = self.rfile.read(int(self.headers["Content-Length"]))
                flat_payload, mapping = flatten_namespace_request(json.loads(body_bytes))
                encoded = json.dumps(flat_payload, ensure_ascii=False).encode("utf-8")
                with httpx.Client(trust_env=False, timeout=90) as client:
                    with client.stream(
                        "POST",
                        f"http://127.0.0.1:{port}{self.path}",
                        content=encoded,
                        headers={
                            "Authorization": "Bearer " + env["WENJIN_TUTOR_SESSION_KEY"],
                            "content-type": "application/json",
                        },
                    ) as resp:
                        self.send_response(resp.status_code)
                        self.send_header(
                            "Content-type", resp.headers.get("content-type", "text/event-stream")
                        )
                        self.send_header("Connection", "close")
                        self.end_headers()
                        for line in resp.iter_lines():
                            self.wfile.write(
                                (restore_namespace_event(line, mapping) + "\n").encode("utf-8")
                            )
                            self.wfile.flush()

        srv = ThreadingHTTPServer(("127.0.0.1", 0), Adapter)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            cfg = (
                f'model_provider="offline"\nmodel="{ALIAS}"\nmodel_context_window={context_size}\n'
                f"model_instructions_file={json.dumps(str(policy))}\n"
                'check_for_update_on_startup=false\napproval_policy="never"\nweb_search="disabled"\n'
                "[features]\nshell_tool=false\n"
                f'[model_providers.offline]\nname="offline"\nbase_url="http://127.0.0.1:{srv.server_port}/v1"\n'
                'wire_api="responses"\nenv_key="WENJIN_TUTOR_SESSION_KEY"\n'
                "stream_max_retries=0\nrequest_max_retries=0\n"
                f"[mcp_servers.wenjin]\ncommand={json.dumps(sys.executable)}\n"
                f"args={json.dumps(['-I', str(ROOT / 'integrations/run_mcp.py'), '--home', str(home)])}\n"
                'enabled_tools=["list_projects","get_learning_dashboard","get_check_summary","get_diagnosis","get_mistakes","get_next_step","get_learning_session"]\n'
                "startup_timeout_sec=30\nrequired=true\n"
            )
            (codex_home / "config.toml").write_text(cfg, encoding="utf-8")
            proc = subprocess.Popen(
                [
                    find_codex_binary(),
                    "exec",
                    "--ephemeral",
                    "--skip-git-repo-check",
                    "--sandbox",
                    "read-only",
                    "--json",
                    QUESTION,
                ],
                env=env,
                cwd=cwd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                encoding="utf-8",
                errors="replace",
            )
            try:
                stdout, _ = proc.communicate(timeout=150)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.communicate()
                raise
            events = [json.loads(line) for line in stdout.splitlines() if line.strip()]
            calls = [
                e["item"]
                for e in events
                if e.get("type") == "item.completed"
                and e["item"].get("type") == "mcp_tool_call"
                and e["item"].get("server") == "wenjin"
            ]
            called = [item["tool"] for item in calls]
            assert proc.returncode == 0 and any(
                e.get("type") == "turn.completed" for e in events
            ), called
            assert called[:2] == ["list_projects", "get_learning_dashboard"], called
            if expect_session:
                assert called[2:3] == ["get_learning_session"], called
                assert calls[1]["arguments"].get("intent") == "resume"
            for item in calls:
                assert item["status"] == "completed" and not item.get("error"), item["tool"]
                assert item.get("result") and not item["result"].get("isError"), item["tool"]
                if item["tool"] != "list_projects":
                    assert item["arguments"].get("project_id") == pid
            print("PASS: real codex exec + local Qwen called", called, flush=True)
            return called
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--snapshot", action="store_true", help="test a disposable copy of the local MCP library"
    )
    parser.add_argument(
        "--codex-exec",
        action="store_true",
        help="also verify real `codex exec` autonomous MCP calls via local Qwen namespace adapter",
    )
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="wenjin-qa-", ignore_cleanup_errors=True) as folder:
        root = Path(folder)
        home = root / "companion"
        pid = prepare(home, args.snapshot)
        asyncio.run(verify(root, home, pid))
        if args.codex_exec:
            verify_codex_exec(root, home, pid, expect_session=True)
