"""Single-worker Streamable HTTP gateway for the Wenjin learning tools."""

from __future__ import annotations

import argparse
import asyncio
from contextlib import asynccontextmanager
from html import escape
import secrets
from urllib.parse import urlsplit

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
    def __init__(self, issuer, api, web, callbacks, transport, workbuddy, loopback):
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
        self.grants = Grants(self.issuer, set(callbacks), workbuddy=workbuddy, loopback=loopback)
        self.transport = transport
        self.authenticator = ClientAuthenticator(self.grants)
        self.token_handler = TokenHandler(self.grants, self.authenticator)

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
        grant = self.grants.access.get(value) or self.grants.refresh.get(value)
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
            return HTMLResponse(
                f'<meta charset="utf-8"><p>先在同一浏览器中<a href="{escape(self.web)}/login" target="_blank" rel="noopener noreferrer">登录问津</a>，再返回本页刷新。请勿向聊天窗口发送密码或令牌。</p>',
                status_code=401,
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
button{{font:inherit;color:white;background:#146958;border:none;border-radius:8px;padding:8px 16px;margin:6px 4px 0 0}}
code{{overflow-wrap:anywhere}}button:last-child{{background:#e4ece9;color:#21473d}}</style>
<main><small>桂子问津 · 学习项目</small><h1>允许客户端访问学习记录？</h1>
<p>当前账号 <strong>{escape(str(account["username"]))}</strong></p>
<p>客户端自报名称 <b>{escape(approval.client.client_name or "未命名")}</b><br>
回调地址 <code>{escape(str(approval.params.redirect_uri))}</code></p>
<p>读取权限包括项目、目标、最近一条学习自述、复习和诊断摘要。客户端可能将这些内容交给模型处理。</p>
{"<p>写入权限还允许建项目、修改目标、保存学习自述和启动核查。不能提交成绩。</p>" if write else ""}
<p>仅在你主动发起连接并核对回调地址后授权。授权最长 8 小时。退出网页不会立即撤销连接。</p>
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

    async def __call__(self, scope, receive, send):
        token = scope["user"].access_token
        grant = self.grants.access.get(token.token)
        if grant is None:
            return await PlainTextResponse("Authorization expired", 401)(scope, receive, send)
        try:
            account = await self.account(grant.session)
        except (httpx.HTTPError, ValueError):
            return await PlainTextResponse("Wenjin unavailable", 503)(scope, receive, send)
        if (
            not account
            or account["user_id"] != token.subject
            or self.grants.access.get(token.token) is not grant
        ):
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
        async with self.backend(grant.session) as client:
            server = create_server(client=client, web=self.web, writable=WRITE in token.scopes)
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
        if request.headers.getlist("host") != [self.authority]:
            return await PlainTextResponse("Invalid host", 400)(scope, receive, send)

        async def secure(message):
            if message["type"] == "http.response.start":
                from starlette.datastructures import MutableHeaders

                headers = MutableHeaders(scope=message)
                headers["Cache-Control"] = "no-store"
                # Browsers can send Origin: null for a no-referrer form POST.
                # Preserve the origin for consent, never the ticket or query.
                headers["Referrer-Policy"] = (
                    "strict-origin" if request.url.path == "/consent" else "no-referrer"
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
):
    gateway = Gateway(issuer, api, web, callbacks, transport, workbuddy, loopback)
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


def main():
    import uvicorn

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--issuer", required=True)
    parser.add_argument("--api", required=True)
    parser.add_argument("--web")
    parser.add_argument("--callback", action="append", default=[])
    parser.add_argument(
        "--workbuddy", action="store_true", help="Allow WorkBuddy cloud callback hosts"
    )
    parser.add_argument(
        "--allow-loopback", action="store_true", help="Allow desktop callbacks on /callback"
    )
    parser.add_argument("--port", type=int, default=8791)
    args = parser.parse_args()
    app = create_app(
        args.issuer,
        args.api,
        web=args.web,
        callbacks=args.callback,
        workbuddy=args.workbuddy,
        loopback=args.allow_loopback,
    )
    uvicorn.run(app, host="127.0.0.1", port=args.port, access_log=False, proxy_headers=False)


if __name__ == "__main__":
    main()
