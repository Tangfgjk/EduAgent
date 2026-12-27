"""Project-scoped loopback workspace owned by the stdio process."""

from __future__ import annotations

import asyncio
from contextlib import ExitStack
import os
from pathlib import Path
import secrets
import time

from aiohttp import web
from pydantic import ValidationError

from wenjin.learning import workspace_learning as learning
from wenjin.learning import workspace_memory, workspace_open
from wenjin.learning.companion import (
    CheckSummary,
    Confirmation,
    Diagnosis,
    ListProjects,
    NextStep,
    Project,
)
from wenjin.learning.semantic_assessment import AssessmentUnavailable

ASSETS = Path(__file__).with_name("workspace")
FILES = {
    "/": ("index.html", "text/html"),
    "/workspace.js": ("workspace.js", "text/javascript"),
    "/workspace.css": ("workspace.css", "text/css"),
}
TICKET_SECONDS = 600
SESSION_SECONDS = 7200


class OpenWorkspace(Project):
    """在本机打开只读学习工作台。学习者要求打开项目或网页时调用，将 workspace_url 原样作为可点击链接交给本人，不要代为访问。链接仅可用一次。"""


class OpenLearningSession(OpenWorkspace):
    """学习者明确同意启用正式核查和进度回写后，打开本机学习工作台。只返回一次性链接，由本人在页面开始核查并提交答案。"""

    read_only = False
    confirmed: Confirmation


def overview(store, project_id, *, writable=False):
    summary = CheckSummary(project_id=project_id)
    project = summary.load(store)
    data = summary.snapshot(project, limit=None)
    step = NextStep(project_id=project_id).snapshot(store, project)
    for row in data["objectives"]:
        row["can_open"] = workspace_open.configured() and not project.lesson_evidence.get(
            row["objective_id"]
        )
        row["can_generate"] = (
            bool(learning.family(data["name"], step["goal"]["summary"], row["objective_name"]))
            and row["required_evidence_kind"] != "explanation"
        )
    result = {
        **data,
        "library": library_label(),
        **{key: step[key] for key in ("goal", "next", "reviews_due")},
        "check": learning.public_check(project.pending_question),
        "tutor": (
            "模拟判分 · 临时库"
            if os.getenv("WENJIN_TUTOR_MODEL") == "wenjin-demo-423"
            else "本地模型"
        )
        if workspace_open.configured()
        else "本地模拟",
    }
    saved = workspace_memory.bookmarks(store, project) if writable else {}
    if writable:
        result["can_bookmark"] = store.supports_practice_bookmarks()
        result["profile"] = (
            project.learner_profile.model_dump(
                include={"prior_knowledge", "time_budget", "preferences", "target_level"}
            )
            if project.learner_profile
            else {}
        )
        result["last_note"] = step["last_self_report"] if not project.pending_question else None
    return workspace_memory.plan(project, result, saved)


def library_label():
    home = Path(os.environ.get("WENJIN_HOME", ".")).resolve()
    root = Path.home() / ".wenjin"
    if home == (root / "companion").resolve():
        return "津津共享库 · 本机"
    if home == (root / "study").resolve():
        return "独立长期库 · 本机"
    return "本地学习库"


class Workspace:
    def __init__(self, store, *, model_factory=None):
        self.store = store
        self.model_factory = model_factory
        self.models = ExitStack()
        self.model_lock = asyncio.Lock()
        self.model_timeout = None
        self.runner = None
        self.lock = asyncio.Lock()
        self.tickets = {}
        self.sessions = {}

    async def _start(self):
        app = web.Application(client_max_size=16384)
        app.router.add_route("*", "/{path:.*}", self.handle)
        runner = web.AppRunner(app, access_log=None, shutdown_timeout=1)
        await runner.setup()
        try:
            await web.TCPSite(runner, "127.0.0.1", 0).start()
        except BaseException:
            await runner.cleanup()
            raise
        self.host = "127.0.0.1:" + str(runner.addresses[0][1])
        self.origin = "http://" + self.host
        self.runner = runner

    async def close(self):
        if self.runner:
            await self.runner.cleanup()
            self.runner = None
        self.sessions.clear()
        self.tickets.clear()
        if self.model_timeout:
            self.model_timeout.cancel()
        async with self.model_lock:
            await asyncio.to_thread(self.models.close)

    def touch_model(self):
        if self.model_timeout:
            self.model_timeout.cancel()
        self.model_timeout = asyncio.get_running_loop().call_later(
            900, lambda: asyncio.create_task(self.stop_idle_model())
        )

    async def stop_idle_model(self):
        async with self.model_lock:
            if (
                self.model_timeout
                and self.model_timeout.when() <= asyncio.get_running_loop().time()
            ):
                self.model_timeout = None
                await asyncio.to_thread(self.models.close)

    async def enable_model(self):
        async with self.model_lock:
            if not workspace_open.configured():
                try:
                    await asyncio.to_thread(self.models.enter_context, self.model_factory())
                except (SystemExit, Exception):
                    return web.Response(status=503)
                self.touch_model()
            return web.json_response({"enabled": True})

    def _grant(self, pool, project_id, lifetime):
        now = time.monotonic()
        for key, (_, expiry) in list(pool.items()):
            if expiry <= now:
                del pool[key]
        if len(pool) >= 128:
            del pool[next(iter(pool))]
        token = secrets.token_urlsafe(32)
        pool[token] = (project_id, now + lifetime)
        return token

    async def issue(self, request: OpenWorkspace):
        await asyncio.to_thread(request.load, self.store)
        async with self.lock:
            if not self.runner:
                await self._start()
            lesson = learning.Lesson(request.project_id, isinstance(request, OpenLearningSession))
            ticket = self._grant(self.tickets, lesson, TICKET_SECONDS)
            return {
                "workspace_url": self.origin + "/#" + ticket,
                "expires_in": TICKET_SECONDS,
                "single_use": True,
                "space": "local",
                "allow_checks": lesson.writable,
            }

    async def handle(self, request):
        try:
            response = await self.dispatch(request)
        except (LookupError, ValidationError):
            response = web.Response(status=404)
        except AssessmentUnavailable:
            response = web.Response(status=503)
        except (RuntimeError, ValueError):
            response = web.Response(status=409)
        except Exception:
            response = web.Response(status=500)
        response.headers.update(
            {
                "Cache-Control": "no-store",
                "Referrer-Policy": "no-referrer",
                "X-Content-Type-Options": "nosniff",
                "Cross-Origin-Resource-Policy": "same-origin",
                "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; "
                "connect-src 'self'; img-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'",
            }
        )
        return response

    async def dispatch(self, request):
        if (
            request.headers.get("Host") != self.host
            or request.headers.get("Origin", self.origin) != self.origin
        ):
            return web.Response(status=403)
        if request.method == "GET" and request.path in FILES and not request.query:
            name, mime = FILES[request.path]
            return web.Response(
                body=(ASSETS / name).read_bytes(), content_type=mime, charset="utf-8"
            )
        if request.method != "POST" or request.headers.get("Origin") != self.origin:
            return web.Response(status=403)
        auth = request.headers.get("Authorization", "")
        if not auth.startswith("Bearer "):
            return web.Response(status=401)
        key = auth[7:]
        if request.path == "/session" and not request.query:
            project, expires = self.tickets.pop(key, (None, 0))
            if not project or expires <= time.monotonic():
                return web.Response(status=401)
            return web.json_response(
                {"session": self._grant(self.sessions, project, SESSION_SECONDS)}
            )

        lesson, expires = self.sessions.get(key, (None, 0))
        if not lesson or expires <= time.monotonic():
            return web.Response(status=401)
        project = lesson.project
        if self.model_timeout:
            self.touch_model()
        if request.path == "/model/start" and not request.query:
            if not lesson.writable or not self.model_factory:
                return web.Response(status=403)
            if request.content_type != "application/json":
                return web.Response(status=415)
            body = await request.json()
            if (
                not isinstance(body, dict)
                or list(body) != ["confirmed"]
                or body["confirmed"] is not True
            ):
                return web.Response(status=422)
            return await self.enable_model()
        if request.path == "/overview" and not request.query:
            result = await asyncio.to_thread(
                overview, self.store, project, writable=lesson.writable
            )
            check = result["check"]
            if lesson.writable and check and check.get("format") == "open":
                row = await asyncio.to_thread(
                    self.store.get_interaction, project, check["question_id"]
                )
                if row and row.result.get("final") is False:
                    check["draft"] = row.user_answer
            return web.json_response(
                {
                    **result,
                    "allow_checks": lesson.writable,
                    "can_start_model": bool(
                        lesson.writable and self.model_factory and not workspace_open.configured()
                    ),
                }
            )
        if request.path == "/mistakes" and not request.query:
            if not lesson.writable:
                return web.Response(status=403)
            return web.json_response(
                await asyncio.to_thread(workspace_memory.review_list, self.store, project)
            )
        if not request.query and request.path in (
            "/bookmark",
            "/profile",
            "/tutor",
            "/check/start",
            "/check/submit",
            "/check/open",
            "/check/essay",
        ):
            if request.content_type != "application/json":
                return web.Response(status=415)
            if request.path != "/tutor" and not lesson.writable:
                return web.Response(status=403)
            try:
                raw = await request.read()
                if request.path in ("/bookmark", "/profile"):
                    async with lesson.lock:
                        if request.path == "/profile":
                            req = workspace_memory.Profile.model_validate_json(raw)
                            result = await asyncio.to_thread(req.apply, self.store, project)
                        else:
                            req = workspace_memory.BookmarkRequest.model_validate_json(raw)
                            result = await asyncio.to_thread(
                                workspace_memory.bookmark, self.store, lesson, req
                            )
                    return web.json_response(result)
                if request.path == "/tutor":
                    msg = learning.Message.model_validate_json(raw)
                    return web.json_response(await lesson.respond(self.store, msg))
                if request.path in ("/check/open", "/check/essay"):
                    async with lesson.lock:
                        if request.path == "/check/open":
                            result = await workspace_open.register(
                                self.store,
                                project,
                                learning.Begin.model_validate_json(raw),
                                lesson.seen,
                            )
                        else:
                            result = await workspace_open.assess(
                                self.store, project, workspace_open.Essay.model_validate_json(raw)
                            )
                    return web.json_response(result)
                model, op = (
                    (learning.Begin, learning.begin)
                    if request.path == "/check/start"
                    else (learning.Submit, learning.submit)
                )
                params = model.model_validate_json(raw)
                async with lesson.lock:
                    return web.json_response(
                        await asyncio.to_thread(op, self.store, project, params)
                    )
            except ValidationError:
                return web.Response(status=422)
            except web.HTTPRequestEntityTooLarge:
                return web.Response(status=413)
        if request.path == "/diagnosis" and list(request.query) == ["objective_id"]:
            op = Diagnosis(project_id=project, objective_id=request.query["objective_id"])
            return web.json_response(await asyncio.to_thread(op.run, self.store))
        return web.Response(status=404)


async def launch(store, project_id, browser, allow_checks=False):
    """Convenience entry point for local preview without a running MCP host."""
    if project_id == "auto":
        page = ListProjects().run(store)
        rows = page["projects"]
        while rows and len(rows) < page["total"]:
            page = ListProjects(offset=len(rows)).run(store)
            if not page["projects"]:
                break
            rows.extend(page["projects"])
        if not rows:
            raise SystemExit("本机学习库中没有活跃项目，请先在问津创建项目。")
        index = 0
        if len(rows) > 1:
            for i, row in enumerate(rows, 1):
                label = row["name"] if row["name"].isprintable() else "未命名"
                print(i, label, "·", row["project_id"][-8:], "· 版本", row["revision"])
            choice = input("请选择最近项目的编号 > ").strip()
            if not choice.isdecimal() or not 1 <= int(choice) <= len(rows):
                raise SystemExit("编号无效。")
            index = int(choice) - 1
        project_id = rows[index]["project_id"]
    workspace = Workspace(store)
    try:
        request = (
            OpenLearningSession(project_id=project_id, confirmed=True)
            if allow_checks
            else OpenWorkspace(project_id=project_id)
        )
        link = await workspace.issue(request)
        url = link["workspace_url"]
        if browser:
            import webbrowser

            if webbrowser.open(url):
                print("已请求浏览器打开问津。关闭此窗口将结束本地服务。", flush=True)
            else:
                print(url, flush=True)
        else:
            print(url, flush=True)
        await asyncio.sleep(TICKET_SECONDS + SESSION_SECONDS)
    finally:
        await workspace.close()
