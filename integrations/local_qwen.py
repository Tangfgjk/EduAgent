"""Run the Wenjin workspace with its own private, offline llama.cpp process."""

import argparse
import asyncio
from contextlib import contextmanager, nullcontext
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import time

import httpx

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / "artifacts" / "local-llm"
SERVER = RUNTIME / "llama-b13721" / "llama-server.exe"
MODEL = RUNTIME / "Qwen3-4B-Instruct-2507-Q4_K_M.gguf"
ALIAS = "wenjin-qwen3-4b"


@contextmanager
def local_server(*, context_size=8192):
    if not SERVER.is_file() or not MODEL.is_file():
        raise SystemExit("缺少本地推理程序或模型，请查看 integrations/LOCAL-QWEN.md。")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = str(sock.getsockname()[1])
    key = secrets.token_urlsafe(32)
    settings = dict(
        WENJIN_TUTOR_PORT=port,
        WENJIN_TUTOR_MODEL=ALIAS,
        WENJIN_TUTOR_PROFILE="qwen-local",
        WENJIN_TUTOR_SESSION_KEY=key,
    )
    previous = {k: os.environ.get(k) for k in settings}
    command = [
        str(SERVER),
        "--offline",
        "--host",
        "127.0.0.1",
        "--port",
        port,
        "-m",
        str(MODEL),
        "--alias",
        ALIAS,
        "-c",
        str(context_size),
        "-np",
        "1",
        "--cache-ram",
        "256",
        "--device",
        "Vulkan0",
        "-ngl",
        "99",
        "--no-webui",
        "--seed",
        "42",
        "--temp",
        "0",
        "--jinja",
    ]
    # stdout belongs to the MCP stdio protocol when launched from the workspace.
    print("正在加载本地 Qwen 并预热显卡…", file=sys.stderr, flush=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith("LLAMA_")}
    env.update(GGML_VK_VISIBLE_DEVICES="0", LLAMA_API_KEY=key)
    proc = subprocess.Popen(
        command,
        env=env,
        cwd=RUNTIME,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        with httpx.Client(
            base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=60
        ) as client:
            deadline = time.monotonic() + 100
            while time.monotonic() < deadline and proc.poll() is None:
                try:
                    if client.get("/health", timeout=1).status_code == 200:
                        break
                except httpx.TransportError:
                    pass
                time.sleep(0.4)
            else:
                raise SystemExit("本地模型启动失败，请检查 Vulkan 显卡、可用显存和模型文件。")
            if client.post("/v1/chat/completions", json={}).status_code != 401:
                raise SystemExit("本地服务未启用鉴权。")
            headers = {"Authorization": "Bearer " + key}
            client.post(
                "/v1/chat/completions",
                headers=headers,
                json={
                    "model": ALIAS,
                    "messages": [{"role": "user", "content": "你好"}],
                    "max_tokens": 2,
                },
            ).raise_for_status()
        os.environ.update(settings)
        yield
    finally:
        for k, v in previous.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


async def workspace(home, args):
    os.environ["WENJIN_HOME"] = str(home)
    from wenjin.learning.companion import CreateProject
    from wenjin.learning.storage import LearningStore
    from wenjin.learning.workspace_server import launch

    store = LearningStore(home / "learning")
    if args.workspace:
        pid = args.workspace
        print("本机学习库，正式核查会保存进度。", flush=True)
    else:
        pid = CreateProject(
            name="问津 · 长期学习" if args.study else "问津 · 本地大模型体验",
            goal="在不同学科的具体情境中说明理由并独立应用知识",
            objectives=[
                "惯性",
                "一次方程",
                "英语一般过去时",
                "比喻",
                "机会成本",
                "Python 变量与赋值",
                "平均数与中位数",
            ],
            request_id="qwen-study" if args.study else "qwen-demo",
            confirmed=True,
        ).run(store)["project_id"]
        print(
            "长期学习库，保存接续和正式记录将保留在本机。"
            if args.study
            else "临时体验库，退出后清除。Ctrl+C 结束本机模型。",
            flush=True,
        )
    if args.test:
        from wenjin.learning.workspace_server import OpenLearningSession, Workspace

        ws = Workspace(store, model_factory=local_server)
        try:
            link = await ws.issue(OpenLearningSession(project_id=pid, confirmed=True))
            print(link["workspace_url"], flush=True)
            await asyncio.to_thread(sys.stdin.readline)
        finally:
            await ws.close()
    else:
        await launch(store, pid, args.browser, True)


def choose_library(root, args, ask=input):
    """Never silently change the project used by an existing study shortcut."""
    if args.choose:
        if (root / "companion" / "learning" / "mastery.sqlite3").is_file():
            print("1  继续 Codex / WorkBuddy 的本机项目（与津津共享）")
            print("2  打开原来的独立长期学习库（不与津津共享）")
            choice = ask("请选择学习库 [1/2]，其他输入退出 > ").strip()
            if choice not in ("1", "2"):
                raise SystemExit("已取消，未打开学习库。")
            if choice == "1":
                args.workspace = "auto"
            else:
                args.study = True
        else:
            args.study = True
    if args.study:
        return root / "study"
    if args.workspace:
        return root / "companion"
    return None


def main():
    parser = argparse.ArgumentParser()
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--test", action="store_true", help="临时库浏览器测试，标准输入关闭即退出")
    parser.add_argument("--browser", action="store_true")
    source.add_argument("--choose", action="store_true", help="选择津津项目或独立长期学习库")
    source.add_argument("--study", action="store_true", help="打开独立的本机长期学习库")
    source.add_argument("--workspace", metavar="PROJECT_ID", help="启用本机学习库并保存核查")
    args = parser.parse_args()
    if args.test and args.browser:
        parser.error("--test only supports an isolated temporary project")
    sys.path.insert(0, str(ROOT))
    home = choose_library(Path.home() / ".wenjin", args)
    with nullcontext() if args.test else local_server():
        if home:
            asyncio.run(workspace(home, args))
        else:
            with tempfile.TemporaryDirectory(prefix="wenjin-qwen-") as home:
                asyncio.run(workspace(Path(home), args))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
