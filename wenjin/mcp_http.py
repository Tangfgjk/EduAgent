"""Single-worker Streamable HTTP gateway for the Wenjin learning tools."""

from __future__ import annotations

import argparse
import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from html import escape
import json
import os
import secrets
import time
from urllib.parse import quote, urlsplit

import httpx
from mcp.server.auth.handlers.authorize import AuthorizationHandler
from mcp.server.auth.handlers.metadata import MetadataHandler
from mcp.server.auth.handlers.register import RegistrationHandler
from mcp.server.auth.handlers.token import TokenHandler
from mcp.server.auth.middleware.bearer_auth import BearerAuthBackend, RequireAuthMiddleware
from mcp.server.auth.middleware.client_auth import AuthenticationError, ClientAuthenticator
from mcp.server.auth.provider import ProviderTokenVerifier
from mcp.server.auth.routes import (
    build_metadata,
    build_resource_metadata_url,
    create_protected_resource_routes,
)
from mcp.server.auth.settings import ClientRegistrationOptions, RevocationOptions
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import RequestBodyLimitMiddleware, TransportSecuritySettings
from pydantic import AnyHttpUrl
from starlette.applications import Starlette
from starlette.middleware.authentication import AuthenticationMiddleware
from starlette.requests import Request
from starlette.responses import (
    HTMLResponse,
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
    Response,
)
from starlette.routing import Route

from wenjin.mcp_oauth import READ, SCOPES, WRITE, Grants
from wenjin.mcp_server import create_server, validate_origin


class Gateway:
    def __init__(
        self,
        issuer,
        api,
        web,
        callbacks,
        transport,
        workbuddy,
        loopback,
        state_db=None,
        state_key=None,
    ):
        self.issuer = validate_origin(issuer)
        self.web = validate_origin(web or issuer)
        self.api = validate_origin(api)
        self.authority = urlsplit(self.issuer).netloc
        if (
            urlsplit(self.web).hostname != urlsplit(self.issuer).hostname
            or urlsplit(self.web).scheme != urlsplit(self.issuer).scheme
        ):
            raise ValueError("The gateway and Wenjin login must share a cookie host and scheme")
        for callback in callbacks:
            u = urlsplit(callback)
            if (
                u.scheme != "https"
                or not u.hostname
                or u.username is not None
                or u.fragment
                or "*" in callback
            ):
                raise ValueError("Configure exact HTTPS callbacks only")
        self.grants = Grants(
            self.issuer,
            set(callbacks),
            workbuddy=workbuddy,
            loopback=loopback,
            state_db=state_db,
            state_key=state_key,
        )
        self.transport = transport
        self.authenticator = ClientAuthenticator(self.grants)
        self.token_handler = TokenHandler(self.grants, self.authenticator)
        self._manage_csrf: dict[str, tuple[str, float]] = {}

    def _issue_manage_csrf(self, user_id: str) -> str:
        now = time.time()
        for uid, (_, exp) in list(self._manage_csrf.items()):
            if exp <= now:
                del self._manage_csrf[uid]
        token = secrets.token_urlsafe(32)
        self._manage_csrf[user_id] = (token, now + 600)
        return token

    def _verify_manage_csrf(self, user_id: str, value: str) -> bool:
        item = self._manage_csrf.get(user_id)
        if not item or item[1] <= time.time():
            return False
        return secrets.compare_digest(item[0].encode(), value.encode())

    async def healthz(self, _request: Request):
        return JSONResponse({"status": "ok", "persistent": self.grants.persistent})

    async def readyz(self, _request: Request):
        ready = False
        if await asyncio.to_thread(self.grants.storage_ready):
            try:
                async with httpx.AsyncClient(
                    base_url=self.api, transport=self.transport, trust_env=False, timeout=1.5
                ) as client:
                    response = await client.get("/health/ready")
                    ready = response.status_code == 200 and response.json() == {"status": "ready"}
            except (httpx.HTTPError, ValueError):
                pass
        return JSONResponse(
            {"status": "ready" if ready else "not_ready", "persistent": self.grants.persistent},
            status_code=200 if ready else 503,
        )

    async def revoke(self, request):
        # SDK 1.30's RevocationRequest requires a client_secret form key even
        # for public PKCE clients. Authenticate with the SDK, then revoke both
        # credentials without revealing whether another client's token exists.
        try:
            client = await self.authenticator.authenticate_request(request)
        except AuthenticationError:
            return JSONResponse({"error": "invalid_client"}, status_code=401)
        value = (await request.form()).get("token")
        if not isinstance(value, str) or not value:
            return JSONResponse({"error": "invalid_request"}, status_code=400)
        grant = self.grants.lookup_token(value)
        if grant and grant.access.client_id == client.client_id:
            self.grants.drop(grant)
        return Response(status_code=200)

    def backend(self, session):
        return httpx.AsyncClient(
            base_url=self.api,
            headers={"Authorization": "Bearer " + session},
            transport=self.transport,
            follow_redirects=False,
            trust_env=False,
            timeout=15,
        )

    async def token(self, request):
        # The SDK validates PKCE, client, code and redirect. Bind the optional
        # resource parameter at this endpoint as well as during authorization.
        form = await request.form()
        if any(v != self.grants.resource for v in form.getlist("resource")):
            return JSONResponse({"error": "invalid_target"}, status_code=400)
        if any(len(form.getlist(k)) != 1 for k in form):
            return JSONResponse({"error": "invalid_request"}, status_code=400)
        return await self.token_handler.handle(request)

    async def account(self, session):
        if not session or not session.isascii() or not session.isprintable():
            return None
        async with self.backend(session) as client:
            response = await client.get("/api/auth/status")
            if response.status_code in (401, 403):
                return None
            response.raise_for_status()
            account = response.json()
            if account.get("enabled") and account.get("authenticated") and account.get("user_id"):
                return account
        return None

    def _login_prompt_html(
        self, *, heading: str, description: str, return_path: str
    ) -> HTMLResponse:
        next_param = quote(return_path, safe="")
        login_url = f"{self.web}/login?next={next_param}"
        register_url = f"{self.web}/register?next={next_param}"
        return HTMLResponse(
            f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{escape(heading)} · 桂子问津</title>
<style>body{{font:16px/1.7 system-ui;color:#153e39;background:#f1f6f2;margin:0}}
main{{max-width:34rem;margin:8vh auto;background:white;padding:2rem;border-radius:18px}}
.actions{{display:flex;flex-wrap:wrap;gap:.75rem;margin:1.25rem 0 .75rem}}
a.btn{{display:inline-block;text-decoration:none;font-weight:600;color:white;background:#146958;border-radius:8px;padding:9px 18px}}
a.btn.secondary{{background:#e4ece9;color:#21473d}}
p.note{{font-size:.9rem;color:#47645c}}</style>
<main><small>桂子问津 · 学习项目</small><h1>{escape(heading)}</h1>
<p>{escape(description)}</p>
<div class="actions">
<a class="btn" href="{escape(login_url)}">登录桂子问津并继续</a>
<a class="btn secondary" href="{escape(register_url)}">新用户注册</a>
</div>
<p class="note">登录或注册完成后会自动返回本页。请勿向聊天窗口发送密码或令牌。</p></main></html>""",
            status_code=401,
        )

    async def consent(self, request: Request):
        self.grants.expire()
        ticket = request.query_params.get("ticket", "")
        approval = self.grants.pending.get(ticket)
        if not approval:
            return PlainTextResponse("链接已失效，请从客户端重新连接。", status_code=400)
        if request.method == "POST" and request.headers.get("origin") != self.issuer:
            return PlainTextResponse("Invalid origin", status_code=403)
        session = request.cookies.get("wj_token")
        try:
            account = await self.account(session)
        except (httpx.HTTPError, ValueError):
            return PlainTextResponse("暂时无法验证问津登录状态。", status_code=503)
        if not account:
            return self._login_prompt_html(
                heading="先登录桂子问津，再完成授权",
                description="检测到当前浏览器尚未登录桂子问津。点击下方按钮完成登录或注册后，会自动回到本页确认授权。",
                return_path=f"/consent?ticket={quote(ticket, safe='')}",
            )
        if request.method == "GET":
            approval.csrf = secrets.token_urlsafe(32)
            approval.account = account["user_id"]
            write = (
                '<button name="decision" value="wenjin.write">允许读取和写入</button>'
                if WRITE in approval.scopes
                else ""
            )
            return HTMLResponse(f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>授权访问桂子问津</title>
<style>body{{font:16px/1.7 system-ui;color:#153e39;background:#f1f6f2;margin:0}}
main{{max-width:34rem;margin:8vh auto;background:white;padding:2rem;border-radius:18px}}
button{{font:inherit;color:white;background:#146958;border:none;border-radius:8px;padding:8px 16px;margin:6px 4px 0 0;cursor:pointer}}
code{{overflow-wrap:anywhere}}button:last-child{{background:#e4ece9;color:#21473d}}
.notice{{background:#f4f8f6;border-radius:10px;padding:.85rem 1rem;margin:1rem 0;font-size:.92rem;color:#2d5248}}</style>
<main><small>桂子问津 · 学习项目</small><h1>允许客户端访问学习记录？</h1>
<p>当前账号 <strong>{escape(str(account["username"]))}</strong></p>
<p>客户端自报名称 <b>{escape(approval.client.client_name or "未命名")}</b><br>
回调地址 <code>{escape(str(approval.params.redirect_uri))}</code></p>
<p>读取权限包括项目、目标、画像、教学接续、最近学习自述、错题摘要、复习和诊断摘要。客户端可能将这些内容交给模型处理。</p>
{"<p>写入权限还允许建项目、修改目标、保存画像/自述/教学接续和启动核查。不能直接提交成绩。</p>" if write else ""}
<div class="notice"><strong>数据与隐私边界：</strong>宿主聊天窗口中的完整对话不会自动上传到桂子问津，仅保存经你确认的学习记录与网页端正式核查作答。服务端仅记录不含正文内容的匿名接口统计，用于保障稳定性与改进教学体验。</div>
<p>仅在你主动发起连接并核对回调地址后授权。授权最长 8 小时。你可以随时前往<a href="/connections">已授权连接管理</a>撤销授权。</p>
<form method="post"><input type="hidden" name="csrf" value="{approval.csrf}">
<button name="decision" value="wenjin.read">仅允许读取</button>{write}
<button name="decision" value="deny">拒绝</button></form></main></html>""")
        form = await request.form()
        if (
            not approval.csrf
            or not secrets.compare_digest(
                approval.csrf.encode(), str(form.get("csrf", "")).encode()
            )
            or approval.account != account["user_id"]
        ):
            return PlainTextResponse("请重新确认登录账号。", status_code=403)
        try:
            redirect = self.grants.finish(ticket, approval, session, form.get("decision"))
        except ValueError:
            return PlainTextResponse("授权请求失效。", status_code=400)
        return RedirectResponse(redirect, status_code=303)

    async def connections(self, request: Request):
        session = request.cookies.get("wj_token")
        try:
            account = await self.account(session)
        except (httpx.HTTPError, ValueError):
            return PlainTextResponse("暂时无法验证问津登录状态。", status_code=503)
        if not account:
            return self._login_prompt_html(
                heading="先登录桂子问津，再查看已授权连接",
                description="登录后将自动回到本页，你可以随时查看或一键撤销所有外部客户端授权。",
                return_path="/connections",
            )
        user_id = account["user_id"]
        if request.method == "POST":
            if request.headers.get("origin") != self.issuer:
                return PlainTextResponse("Invalid origin", status_code=403)
            form = await request.form()
            if not self._verify_manage_csrf(user_id, str(form.get("csrf", ""))):
                return PlainTextResponse("页面已过期，请刷新后重试。", status_code=403)
            if form.get("all") == "1":
                self.grants.revoke_all_for_subject(user_id)
            else:
                gid = str(form.get("grant_id", "")).strip()
                if gid:
                    self.grants.revoke_grant_for_subject(user_id, gid)
            return RedirectResponse("/connections", status_code=303)
        csrf = self._issue_manage_csrf(user_id)
        items = self.grants.list_grants_for_subject(user_id)
        rows_html = []
        for item in items:
            scope_text = "读取与写入" if WRITE in item["scopes"] else "仅读取"
            exp_text = datetime.fromtimestamp(item["expires_at"], tz=timezone.utc).strftime(
                "%Y-%m-%d %H:%M UTC"
            )
            rows_html.append(
                "<li>"
                f"<div><strong>{escape(item['client_name'])}</strong> · {scope_text} · 有效期至 {exp_text}</div>"
                f'<form method="post" action="/connections/revoke">'
                f'<input type="hidden" name="csrf" value="{csrf}">'
                f'<input type="hidden" name="grant_id" value="{escape(item["grant_id"])}">'
                '<button type="submit">撤销授权</button></form></li>'
            )
        body = (
            "<ul>"
            + "".join(rows_html)
            + "</ul>"
            + f'<form method="post" action="/connections/revoke">'
            f'<input type="hidden" name="csrf" value="{csrf}">'
            '<input type="hidden" name="all" value="1">'
            '<button type="submit" class="danger">撤销全部连接</button></form>'
            if rows_html
            else "<p>当前没有生效中的外部客户端连接。</p>"
        )
        return HTMLResponse(f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>桂子问津 · 已授权连接</title>
<style>body{{font:16px/1.7 system-ui;color:#153e39;background:#f1f6f2;margin:0}}
main{{max-width:38rem;margin:8vh auto;background:white;padding:2rem;border-radius:18px}}
ul{{list-style:none;padding:0;margin:1rem 0}}li{{display:flex;justify-content:space-between;align-items:center;gap:1rem;padding:.75rem 0;border-bottom:1px solid #e4ece9}}
button{{font:inherit;color:white;background:#146958;border:none;border-radius:8px;padding:6px 14px;cursor:pointer}}
button.danger{{background:#b42318;margin-top:.5rem}}</style>
<main><small>桂子问津 · MCP 授权管理</small><h1>已授权的客户端连接</h1>
<p>当前账号 <strong>{escape(str(account["username"]))}</strong></p>
{body}</main></html>""")

    async def __call__(self, scope, receive, send):
        token = scope["user"].access_token
        grant = self.grants.lookup_access(token.token)
        if grant is None:
            return await PlainTextResponse("Authorization expired", 401)(scope, receive, send)
        try:
            account = await self.account(grant.session)
        except (httpx.HTTPError, ValueError):
            return await PlainTextResponse("Wenjin unavailable", 503)(scope, receive, send)
        latest = self.grants.lookup_access(token.token)
        if not account or account["user_id"] != token.subject or latest is None or latest.grant_id != grant.grant_id:
            self.grants.drop(grant)
            return await PlainTextResponse(
                "Authorization expired",
                401,
                headers={
                    "WWW-Authenticate": f'Bearer error="invalid_token", resource_metadata="{self.issuer}/.well-known/oauth-protected-resource/mcp"'
                },
            )(scope, receive, send)
        # One request, one private upstream client. Never forward an MCP token,
        # browser-supplied cookie jar or a caller-selected workspace to Wenjin.
        def _record_usage(tool_name: str, outcome: str, duration_ms: int) -> None:
            self.grants.record_usage(
                subject=token.subject,
                client_name=grant.client_name,
                tool_name=tool_name,
                outcome=outcome,
                duration_ms=duration_ms,
            )

        async with self.backend(grant.session) as client:
            server = create_server(
                client=client,
                web=self.web,
                writable=WRITE in token.scopes,
                on_event=_record_usage,
            )
            manager = StreamableHTTPSessionManager(
                app=server,
                json_response=True,
                stateless=True,
                security_settings=TransportSecuritySettings(
                    enable_dns_rebinding_protection=True,
                    allowed_hosts=[self.authority],
                    allowed_origins=[self.issuer],
                ),
            )
            async with manager.run():
                await manager.handle_request(scope, receive, send)


class Guard:
    def __init__(self, app, authority):
        self.app = app
        self.authority = authority

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        request = Request(scope)
        if request.url.path not in ("/healthz", "/readyz") and request.headers.getlist("host") != [self.authority]:
            return await PlainTextResponse("Invalid host", 400)(scope, receive, send)

        async def secure(message):
            if message["type"] == "http.response.start":
                from starlette.datastructures import MutableHeaders

                headers = MutableHeaders(scope=message)
                headers["Cache-Control"] = "no-store"
                # Browsers can send Origin: null for a no-referrer form POST.
                # Preserve the origin for consent/connections forms, never the ticket or query.
                headers["Referrer-Policy"] = (
                    "strict-origin"
                    if request.url.path in ("/consent", "/connections", "/connections/revoke")
                    else "no-referrer"
                )
                headers["X-Content-Type-Options"] = "nosniff"
                headers["Content-Security-Policy"] = (
                    "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'"
                )
            await send(message)

        await self.app(scope, receive, secure)


def create_app(
    issuer: str,
    api: str,
    *,
    web=None,
    callbacks=(),
    transport=None,
    workbuddy=False,
    loopback=False,
    state_db=None,
    state_key=None,
):
    gateway = Gateway(
        issuer,
        api,
        web,
        callbacks,
        transport,
        workbuddy,
        loopback,
        state_db=state_db,
        state_key=state_key,
    )
    grants = gateway.grants
    resource = AnyHttpUrl(grants.resource)
    origin = AnyHttpUrl(grants.issuer)
    protected = AuthenticationMiddleware(
        RequireAuthMiddleware(gateway, [READ], build_resource_metadata_url(resource)),
        backend=BearerAuthBackend(ProviderTokenVerifier(grants), resource_server_url=resource),
    )
    registration = ClientRegistrationOptions(
        enabled=True, valid_scopes=SCOPES, default_scopes=SCOPES
    )
    metadata = build_metadata(origin, None, registration, RevocationOptions(enabled=True))
    metadata.authorization_endpoint = AnyHttpUrl(grants.issuer + "/oauth/authorize")
    metadata.registration_endpoint = AnyHttpUrl(grants.issuer + "/oauth/register")
    metadata.token_endpoint = AnyHttpUrl(grants.issuer + "/oauth/token")
    metadata.revocation_endpoint = AnyHttpUrl(grants.issuer + "/oauth/revoke")
    metadata.token_endpoint_auth_methods_supported = [
        "none",
        "client_secret_post",
        "client_secret_basic",
    ]
    metadata.revocation_endpoint_auth_methods_supported = (
        metadata.token_endpoint_auth_methods_supported
    )
    routes = create_protected_resource_routes(resource, [origin], SCOPES, "桂子问津")
    # WorkBuddy also discovers resource metadata at the origin root.
    routes.append(
        Route(
            "/.well-known/oauth-protected-resource", routes[0].endpoint, methods=["GET", "OPTIONS"]
        )
    )

    async def register(request):
        try:
            return await RegistrationHandler(grants, registration).handle(request)
        except ValueError:
            return JSONResponse({"error": "invalid_client_metadata"}, status_code=400)

    routes.extend(
        [
            Route(
                "/.well-known/oauth-authorization-server",
                MetadataHandler(metadata).handle,
                methods=["GET"],
            ),
            Route("/oauth/register", register, methods=["POST"]),
            Route("/oauth/authorize", AuthorizationHandler(grants).handle, methods=["GET", "POST"]),
            Route("/oauth/token", gateway.token, methods=["POST"]),
            Route("/oauth/revoke", gateway.revoke, methods=["POST"]),
            Route("/consent", gateway.consent, methods=["GET", "POST"]),
            Route("/connections", gateway.connections, methods=["GET"]),
            Route("/connections/revoke", gateway.connections, methods=["POST"]),
            Route("/healthz", gateway.healthz, methods=["GET"]),
            Route("/readyz", gateway.readyz, methods=["GET"]),
            Route("/mcp", protected, methods=["GET", "POST", "DELETE"]),
        ]
    )

    @asynccontextmanager
    async def lifespan(_app):
        # Don't retain expired upstream credentials indefinitely on an idle server.
        async def cleanup():
            while True:
                await asyncio.sleep(30)
                grants.expire()

        async with asyncio.TaskGroup() as tasks:
            job = tasks.create_task(cleanup())
            try:
                yield
            finally:
                job.cancel()

    app = Starlette(routes=routes, lifespan=lifespan)
    app.add_middleware(RequestBodyLimitMiddleware, max_body_size=65536)
    app.add_middleware(Guard, authority=gateway.authority)
    return app


def _env_flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


def main():
    import uvicorn

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--issuer", default=os.environ.get("WENJIN_MCP_ISSUER"))
    parser.add_argument("--api", default=os.environ.get("WENJIN_MCP_API"))
    parser.add_argument("--web", default=os.environ.get("WENJIN_MCP_WEB"))
    parser.add_argument("--callback", action="append", default=[])
    parser.add_argument(
        "--workbuddy",
        action="store_true",
        default=_env_flag("WENJIN_MCP_WORKBUDDY"),
        help="Allow WorkBuddy cloud callback hosts",
    )
    parser.add_argument(
        "--allow-loopback",
        action="store_true",
        default=_env_flag("WENJIN_MCP_ALLOW_LOOPBACK"),
        help="Allow desktop callbacks on /callback",
    )
    parser.add_argument(
        "--state-db",
        default=os.environ.get("WENJIN_MCP_STATE_DB"),
        help="SQLite file for persistent OAuth client registrations and grants",
    )
    parser.add_argument(
        "--host",
        default=os.environ.get("WENJIN_MCP_HOST", "127.0.0.1"),
        help="Bind host (defaults to 127.0.0.1; use 0.0.0.0 inside containers mapped to 127.0.0.1)",
    )
    parser.add_argument("--port", type=int, default=int(os.environ.get("WENJIN_MCP_PORT", "8791")))
    parser.add_argument(
        "--usage-summary",
        action="store_true",
        help="Print privacy-safe anonymous usage summary from --state-db and exit",
    )
    parser.add_argument(
        "--days",
        type=int,
        default=30,
        help="Window in days for --usage-summary (1-90, default 30)",
    )
    args = parser.parse_args()
    if args.usage_summary:
        if not args.state_db:
            parser.error("--usage-summary requires --state-db or WENJIN_MCP_STATE_DB")
        grants = Grants(
            args.issuer or "https://wenjin.local",
            set(),
            state_db=args.state_db,
            state_key=os.environ.get("WENJIN_MCP_STATE_KEY") or None,
        )
        print(json.dumps(grants.usage_summary(days=args.days), ensure_ascii=False, indent=2))
        return
    if not args.issuer or not args.api:
        parser.error("--issuer and --api (or WENJIN_MCP_ISSUER / WENJIN_MCP_API) are required")
    env_callbacks = [c.strip() for c in os.environ.get("WENJIN_MCP_CALLBACKS", "").split(",") if c.strip()]
    app = create_app(
        args.issuer,
        args.api,
        web=args.web,
        callbacks=[*env_callbacks, *args.callback],
        workbuddy=args.workbuddy,
        loopback=args.allow_loopback,
        state_db=args.state_db or None,
        state_key=os.environ.get("WENJIN_MCP_STATE_KEY") or None,
    )
    uvicorn.run(app, host=args.host, port=args.port, access_log=False, proxy_headers=False)


if __name__ == "__main__":
    main()
