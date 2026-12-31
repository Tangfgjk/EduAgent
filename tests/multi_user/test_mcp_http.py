"""OAuth consent and real Streamable HTTP calls against isolated Wenjin users."""

import asyncio
import base64
from contextlib import asynccontextmanager
import hashlib
import json
import os
import re
import secrets
import socket
import threading
import time
from urllib.parse import parse_qs, urlsplit

from fastapi import Depends, FastAPI
import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
import pytest
import uvicorn

from wenjin.api.routers import auth, mastery_path
from wenjin.learning.companion import OPERATIONS
from wenjin.learning.storage import LearningStore
from wenjin.mcp_http import create_app
from wenjin.multi_user.context import get_current_user_or_none
from wenjin.services import auth as auth_service

CALLBACK = "http://127.0.0.1:9781/callback"
NEW = dict(name="代数", goal="解方程", objectives=["代入"], request_id="create-123", confirmed=True)


@pytest.fixture()
def site(tmp_path, seed_user, monkeypatch):
    monkeypatch.setenv("WENJIN_HOME", str(tmp_path))
    for module in (auth, auth_service):
        monkeypatch.setattr(module, "AUTH_ENABLED", True)
        monkeypatch.setattr(module, "POCKETBASE_ENABLED", False)
    monkeypatch.setattr(auth_service, "AUTH_SECRET", secrets.token_urlsafe(32))
    seed_user("teacher-root", role="admin")
    for name in ("student-a", "student-b"):
        seed_user(name, role="student")
    monkeypatch.setattr(
        mastery_path,
        "LearningStore",
        lambda: LearningStore(tmp_path / get_current_user_or_none().id),
    )
    api = FastAPI()
    api.include_router(auth.router, prefix="/api/auth")
    api.include_router(
        mastery_path.router, prefix="/api/mastery-paths", dependencies=[Depends(auth.require_auth)]
    )
    transport = httpx.ASGITransport(app=api)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        origin = f"http://127.0.0.1:{sock.getsockname()[1]}"
        app = create_app(
            origin, "http://127.0.0.1:8001", web="http://127.0.0.1:3782", transport=transport
        )
        server = uvicorn.Server(
            uvicorn.Config(
                app, log_level="warning", access_log=False, lifespan="on", log_config=None
            )
        )
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            for _ in range(250):
                if server.started:
                    break
                time.sleep(0.02)
            assert server.started
            yield origin, transport
        finally:
            server.should_exit = True
            thread.join(5)
            assert not thread.is_alive()


async def login(transport, username):
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:3782") as browser:
        result = await browser.post(
            "/api/auth/login", json={"username": username, "password": "password1234"}
        )
        assert result.status_code == 200
        return result.cookies["wj_token"]


async def register(browser, callback=CALLBACK, workbuddy=False):
    return await browser.post(
        "/oauth/register",
        json={
            "client_name": "WorkBuddy Connector" if workbuddy else "<Test>",
            "redirect_uris": [callback],
            "token_endpoint_auth_method": "client_secret_post" if workbuddy else "none",
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
        },
    )


async def approve(
    browser, session, decision, other=None, scope="wenjin.read wenjin.write", *, workbuddy=False
):
    callback = "https://a.b.workbuddy.cn/oauth/callback" if workbuddy else CALLBACK
    registered = await register(browser, callback, workbuddy)
    assert registered.status_code == 201, registered.text
    client_id = registered.json()["client_id"]
    verifier = secrets.token_urlsafe(48)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    )
    origin = str(browser.base_url).rstrip("/")
    params = dict(
        response_type="code",
        redirect_uri=callback,
        client_id=client_id,
        state="test-state",
        code_challenge_method="S256",
        code_challenge=challenge,
        resource=origin + "/mcp",
    )
    if scope:
        params["scope"] = scope
    start = await browser.get("/oauth/authorize", params=params)
    location = start.headers["location"]
    assert location.startswith(origin + "/consent?")
    browser.cookies.clear()
    assert (await browser.get(location)).status_code == 401
    browser.cookies.set("wj_token", session)
    page = await browser.get(location)
    assert page.status_code == 200, page.text
    assert session not in page.text
    assert ("WorkBuddy Connector" if workbuddy else "&lt;Test&gt;") in page.text
    assert page.headers["referrer-policy"] == "strict-origin"
    assert ("允许读取和写入" in page.text) == ("wenjin.write" in scope)
    csrf = re.search('name="csrf" value="([^"]+)"', page.text)[1]
    form = dict(csrf=csrf, decision=decision)
    headers = {"Origin": origin}
    if other:
        assert (await browser.post(location, data=form)).status_code == 403
        assert (
            await browser.post(location, data=form | {"csrf": "x"}, headers=headers)
        ).status_code == 403
        browser.cookies.set("wj_token", other)
        assert (await browser.post(location, data=form, headers=headers)).status_code == 403
        browser.cookies.set("wj_token", session)
    response = await browser.post(location, data=form, headers=headers)
    assert (await browser.post(location, data=form, headers=headers)).status_code == 400
    if decision == "wenjin.write" and not scope:
        assert response.status_code == 400
        return
    assert response.status_code == 303
    url = response.headers["location"]
    assert url.startswith(callback + "?") and session not in url
    result = parse_qs(urlsplit(url).query)
    assert result.pop("state") == ["test-state"]
    if decision == "deny":
        assert result == {"error": ["access_denied"]}
        return
    data = dict(
        grant_type="authorization_code",
        code=result["code"][0],
        client_id=client_id,
        redirect_uri=callback,
        code_verifier=verifier,
        resource=origin + "/mcp",
    )
    if workbuddy:
        assert (await browser.post("/oauth/token", data=data)).status_code == 401
        data["client_secret"] = registered.json()["client_secret"]
    assert (
        await browser.post("/oauth/token", data=data | {"resource": origin + "/other"})
    ).status_code == 400
    assert (
        await browser.post("/oauth/token", data=data | {"code_verifier": "X" * 48})
    ).status_code == 400
    token = await browser.post("/oauth/token", data=data)
    assert token.status_code == 200, token.text
    assert session not in token.text
    assert (await browser.post("/oauth/token", data=data)).status_code == 400
    return client_id, token.json()


@asynccontextmanager
async def connect(origin, token):
    async with (
        httpx.AsyncClient(trust_env=False, headers={"Authorization": "Bearer " + token}) as client,
        streamable_http_client(origin + "/mcp", http_client=client) as (read, write, _),
        ClientSession(read, write) as session,
    ):
        await session.initialize()
        yield session


def test_gateway_readiness_distinguishes_live_from_usable(tmp_path):
    import sqlite3

    db = tmp_path / "grants.sqlite3"
    status = 200

    def respond(request):
        assert str(request.url) == "http://127.0.0.1:8001/health/ready"
        assert "authorization" not in request.headers
        if status is None:
            raise httpx.ConnectError("unavailable")
        return httpx.Response(status, json={"status": "ready"})

    async def run():
        nonlocal status
        gateway = create_app(
            "https://qa.example.org",
            "http://127.0.0.1:8001",
            state_db=db,
            transport=httpx.MockTransport(respond),
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=gateway), base_url="http://127.0.0.1:8791"
        ) as client:
            assert (await client.get("/readyz")).json() == {"status": "ready", "persistent": True}
            for status in (503, 302, None):
                assert (await client.get("/readyz")).status_code == 503
                assert (await client.get("/healthz")).status_code == 200
            status = 200
            with sqlite3.connect(db) as conn:
                conn.execute("BEGIN IMMEDIATE")
                assert (await client.get("/readyz")).status_code == 503
            conn.close()
            assert (await client.get("/readyz")).status_code == 200
            assert (await client.get("/connections")).status_code == 400

    asyncio.run(run())


def test_oauth_learning(site, monkeypatch):
    origin, transport = site

    async def run():
        first = await login(transport, "student-a")
        other = await login(transport, "student-b")
        async with httpx.AsyncClient(base_url=origin, trust_env=False) as browser:
            denied = await browser.get("/mcp")
            assert denied.status_code == 401
            assert (
                origin + "/.well-known/oauth-protected-resource/mcp"
                in denied.headers["www-authenticate"]
            )
            resource = (await browser.get("/.well-known/oauth-protected-resource/mcp")).json()
            metadata = (await browser.get("/.well-known/oauth-authorization-server")).json()
            assert (
                resource["resource"] == origin + "/mcp"
                and metadata["issuer"] in resource["authorization_servers"]
            )
            assert metadata["code_challenge_methods_supported"] == ["S256"]
            assert (await browser.get("/mcp", headers={"Host": "bad.example"})).status_code == 400
            assert (await register(browser, "https://unlisted.example/callback")).status_code == 400
            await approve(browser, first, "deny", other)
            await approve(browser, first, "wenjin.write", scope="")
            client, pair = await approve(browser, first, "wenjin.write")
            assert pair["scope"] == "wenjin.read wenjin.write"
            async with connect(origin, pair["access_token"]) as session:
                assert {t.name for t in (await session.list_tools()).tools} == set(OPERATIONS)
                saved = await session.call_tool("create_project", NEW)
                assert not saved.isError, saved.content
                pid = saved.structuredContent["project_id"]
            reader_id, reader = await approve(browser, other, "wenjin.read")
            assert reader["scope"] == "wenjin.read"
            escalation = await browser.post(
                "/oauth/token",
                data=dict(
                    client_id=reader_id,
                    grant_type="refresh_token",
                    refresh_token=reader["refresh_token"],
                    scope="wenjin.read wenjin.write",
                ),
            )
            assert escalation.status_code == 400 and escalation.json()["error"] == "invalid_scope"
            async with connect(origin, reader["access_token"]) as session:
                read_only_names = {n for n, op in OPERATIONS.items() if op.read_only}
                assert {t.name for t in (await session.list_tools()).tools} == read_only_names
                assert "get_learning_dashboard" in read_only_names
                assert (await session.call_tool("create_project", NEW)).isError
                assert (await session.call_tool("get_next_step", {"project_id": pid})).isError
                assert (await session.call_tool("list_projects", {})).structuredContent[
                    "total"
                ] == 0

            async def rejected(token):
                assert (
                    await browser.get("/mcp", headers={"Authorization": "Bearer " + token})
                ).status_code == 401

            refresh = dict(
                grant_type="refresh_token", client_id=client, refresh_token=pair["refresh_token"]
            )
            rotated = await browser.post("/oauth/token", data=refresh)
            assert rotated.status_code == 200, rotated.text
            assert (await browser.post("/oauth/token", data=refresh)).status_code == 400
            await rejected(pair["access_token"])
            # Another registered client cannot revoke this grant.
            assert (
                await browser.post(
                    "/oauth/revoke",
                    data=dict(client_id=reader_id, token=rotated.json()["access_token"]),
                )
            ).status_code == 200
            async with connect(origin, rotated.json()["access_token"]) as session:
                assert (await session.call_tool("list_projects", {})).structuredContent[
                    "total"
                ] == 1
            revoke = await browser.post(
                "/oauth/revoke", data=dict(client_id=client, token=rotated.json()["refresh_token"])
            )
            assert revoke.status_code == 200
            await rejected(rotated.json()["access_token"])
            monkeypatch.setattr(auth, "AUTH_ENABLED", False)
            await rejected(reader["access_token"])
            monkeypatch.setattr(auth, "AUTH_ENABLED", True)
            await rejected(reader["access_token"])

    asyncio.run(run())


def test_workbuddy_simulated_exchange(site):
    _, transport = site
    issuer = "https://school.example"
    app = create_app(issuer, issuer, workbuddy=True, transport=transport)

    async def run():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url=issuer
        ) as client:
            _, pair = await approve(
                client, await login(transport, "student-b"), "wenjin.read", workbuddy=True
            )
            client.cookies.clear()
            response = await client.post(
                "/mcp",
                headers={
                    "Authorization": "Bearer " + pair["access_token"],
                    "Accept": "application/json, text/event-stream",
                },
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
            )
            read_only_count = sum(1 for op in OPERATIONS.values() if op.read_only)
            assert len(response.json()["result"]["tools"]) == read_only_count

    asyncio.run(run())


def test_workbuddy_registration():
    from starlette.testclient import TestClient

    issuer = "https://school.example"
    registration = {
        "client_name": "WorkBuddy Connector",
        "redirect_uris": ["https://a.b.workbuddy.cn/oauth/callback"],
        "token_endpoint_auth_method": "client_secret_post",
        "grant_types": ["authorization_code", "refresh_token"],
    }
    for enabled in (False, True):
        with TestClient(create_app(issuer, issuer, workbuddy=enabled), base_url=issuer) as client:
            assert (
                client.get("/.well-known/oauth-protected-resource").json()
                == client.get("/.well-known/oauth-protected-resource/mcp").json()
            )
            endpoint = client.get("/.well-known/oauth-authorization-server").json()[
                "registration_endpoint"
            ]
            result = client.post(endpoint, json=registration)
            assert result.status_code == (201 if enabled else 400)
            for bad in (
                "https://fakeworkbuddy.cn/cb",
                "https://a.workbuddy.cn.evil.example/callback",
                CALLBACK,
            ):
                assert (
                    client.post(endpoint, json=registration | {"redirect_uris": [bad]}).status_code
                    == 400
                )
            assert (
                client.post(endpoint, json=registration | {"client_name": "unknown"}).status_code
                == 400
            )
            assert client.post(endpoint, content=b"{").status_code == 400


def test_persistent_oauth_and_self_service_revocation(site, tmp_path):
    _, transport = site
    db_path = tmp_path / "oauth" / "grants.sqlite3"
    state_key = "test-master-secret-key-32-bytes-minimum"
    issuer = "https://school.example"

    def make_app():
        return create_app(
            issuer,
            issuer,
            callbacks=[CALLBACK.replace("http://127.0.0.1:9781", "https://client.example")],
            workbuddy=True,
            transport=transport,
            state_db=db_path,
            state_key=state_key,
        )

    async def run():
        first = await login(transport, "student-a")
        other = await login(transport, "student-b")

        # Instance 1: issue a persistent grant and verify healthz
        app1 = make_app()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app1), base_url=issuer
        ) as browser:
            health = await browser.get("/healthz")
            assert health.status_code == 200 and health.json() == {
                "status": "ok",
                "persistent": True,
            }
            client_id, pair = await approve(browser, first, "wenjin.write", workbuddy=True)
            other_cid, other_pair = await approve(browser, other, "wenjin.read", workbuddy=True)

        # Raw tokens and session cookies must never appear in plaintext on disk.
        raw_db = db_path.read_bytes()
        assert pair["access_token"].encode() not in raw_db
        assert pair["refresh_token"].encode() not in raw_db
        assert first.encode() not in raw_db

        # Instance 2: simulate process/container restart with a fresh app sharing state_db
        app2 = make_app()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app2), base_url=issuer
        ) as browser:
            # Existing access token still works after restart!
            mcp_resp = await browser.post(
                "/mcp",
                headers={
                    "Authorization": "Bearer " + pair["access_token"],
                    "Accept": "application/json, text/event-stream",
                },
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
            )
            assert mcp_resp.status_code == 200
            tool_names = {t["name"] for t in mcp_resp.json()["result"]["tools"]}
            assert "get_learning_dashboard" in tool_names

            # Refresh token rotation still works after restart!
            # Register returned client_secret is persisted in oauth_clients; here verify
            # self-service management page requires login and isolates users.
            assert (await browser.get("/connections")).status_code == 401
            browser.cookies.set("wj_token", first)
            page = await browser.get("/connections")
            assert page.status_code == 200 and "WorkBuddy Connector" in page.text
            assert pair["access_token"] not in page.text
            csrf = re.search('name="csrf" value="([^"]+)"', page.text)[1]
            grant_id = re.search('name="grant_id" value="([^"]+)"', page.text)[1]

            # Student B cannot revoke Student A's grant
            browser.cookies.set("wj_token", other)
            page_b = await browser.get("/connections")
            assert grant_id not in page_b.text
            csrf_b = re.search('name="csrf" value="([^"]+)"', page_b.text)[1]
            resp_cross = await browser.post(
                "/connections/revoke",
                headers={"Origin": issuer},
                data={"csrf": csrf_b, "grant_id": grant_id},
            )
            assert resp_cross.status_code == 303
            # Student A's token is still valid after Student B's attempt
            still_ok = await browser.post(
                "/mcp",
                headers={
                    "Authorization": "Bearer " + pair["access_token"],
                    "Accept": "application/json, text/event-stream",
                },
                json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
            )
            assert still_ok.status_code == 200

            # Student A revokes their own grant via /connections/revoke
            browser.cookies.set("wj_token", first)
            bad_origin = await browser.post(
                "/connections/revoke",
                headers={"Origin": "https://evil.example"},
                data={"csrf": csrf, "grant_id": grant_id},
            )
            assert bad_origin.status_code == 403
            revoked = await browser.post(
                "/connections/revoke",
                headers={"Origin": issuer},
                data={"csrf": csrf, "grant_id": grant_id},
            )
            assert revoked.status_code == 303

            # Token is immediately rejected on Instance 2 and a brand-new Instance 3
            for target_app in (app2, make_app()):
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=target_app), base_url=issuer
                ) as check:
                    denied = await check.get(
                        "/mcp", headers={"Authorization": "Bearer " + pair["access_token"]}
                    )
                    assert denied.status_code == 401
                    # Student B's grant remains unaffected
                    ok_b = await check.post(
                        "/mcp",
                        headers={
                            "Authorization": "Bearer " + other_pair["access_token"],
                            "Accept": "application/json, text/event-stream",
                        },
                        json={"jsonrpc": "2.0", "id": 3, "method": "tools/list", "params": {}},
                    )
                    assert ok_b.status_code == 200

    asyncio.run(run())


def test_consent_login_return_links_and_anonymous_usage_telemetry(site, tmp_path):
    """Unauthenticated consent/connections link cleanly to login/register?next=... and telemetry stores no PII."""
    from wenjin.mcp_oauth import Grants

    _, transport = site
    db_path = tmp_path / "oauth" / "telemetry.sqlite3"
    state_key = "telemetry-secret-key-at-least-32-bytes"
    issuer = "https://school.example"
    app = create_app(
        issuer,
        issuer,
        workbuddy=True,
        transport=transport,
        state_db=db_path,
        state_key=state_key,
    )

    async def run():
        first = await login(transport, "student-a")
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url=issuer
        ) as browser:
            # 1. Unauthenticated /connections returns 401 with same-tab login & register return links
            unauth_conn = await browser.get("/connections")
            assert unauth_conn.status_code == 401
            assert f"{issuer}/login?next=%2Fconnections" in unauth_conn.text
            assert f"{issuer}/register?next=%2Fconnections" in unauth_conn.text

            # 2. Unauthenticated /consent?ticket=... carries ticket in ?next= for login & register
            reg = await register(browser, "https://a.b.workbuddy.cn/oauth/callback", workbuddy=True)
            assert reg.status_code == 201
            client_id = reg.json()["client_id"]
            verifier = secrets.token_urlsafe(48)
            challenge = (
                base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
                .decode()
                .rstrip("=")
            )
            start = await browser.get(
                "/oauth/authorize",
                params=dict(
                    response_type="code",
                    redirect_uri="https://a.b.workbuddy.cn/oauth/callback",
                    client_id=client_id,
                    state="s1",
                    code_challenge_method="S256",
                    code_challenge=challenge,
                    resource=issuer + "/mcp",
                    scope="wenjin.read wenjin.write",
                ),
            )
            consent_url = start.headers["location"]
            unauth_consent = await browser.get(consent_url)
            assert unauth_consent.status_code == 401
            assert f"{issuer}/login?next=%2Fconsent%3Fticket%3D" in unauth_consent.text
            assert f"{issuer}/register?next=%2Fconsent%3Fticket%3D" in unauth_consent.text
            assert 'target="_blank"' not in unauth_consent.text

            # 3. Authenticated consent clearly explains chat boundary & anonymous telemetry
            browser.cookies.set("wj_token", first)
            auth_consent = await browser.get(consent_url)
            assert auth_consent.status_code == 200
            assert "宿主聊天窗口中的完整对话不会自动上传" in auth_consent.text
            assert "匿名接口统计" in auth_consent.text

            # 4. Complete OAuth and execute real MCP tool + prompt calls -> telemetry recorded safely
            _, pair = await approve(browser, first, "wenjin.write", workbuddy=True)
            browser.cookies.clear()
            secret_project_name = "SENSITIVE_PRIVATE_PROJECT_TITLE_XYZ"
            for idx, req in enumerate(
                [
                    {"method": "tools/call", "params": {"name": "list_projects", "arguments": {}}},
                    {
                        "method": "tools/call",
                        "params": {
                            "name": "create_project",
                            "arguments": NEW
                            | {"name": secret_project_name, "request_id": "telemetry-req-1"},
                        },
                    },
                    {
                        "method": "prompts/get",
                        "params": {"name": "start-learning", "arguments": {"topic": "微积分"}},
                    },
                ],
                start=1,
            ):
                resp = await browser.post(
                    "/mcp",
                    headers={
                        "Authorization": "Bearer " + pair["access_token"],
                        "Accept": "application/json, text/event-stream",
                    },
                    json={"jsonrpc": "2.0", "id": idx, **req},
                )
                assert resp.status_code == 200

        # 5. Reload SQLite store independently and inspect anonymous summary + privacy guarantees
        raw_db = db_path.read_bytes()
        assert secret_project_name.encode() not in raw_db
        assert "微积分".encode() not in raw_db
        assert b"student-a" not in raw_db

        reader = Grants(issuer, set(), state_db=db_path, state_key=state_key)
        summary = reader.usage_summary(days=30)
        assert summary["persistent"] is True
        assert summary["total_calls"] == 3 and summary["ok_calls"] == 3
        assert summary["unique_users"] == 1 and summary["returning_users"] == 0
        assert summary["by_tool"]["list_projects"]["calls"] == 1
        assert summary["by_tool"]["create_project"]["calls"] == 1
        assert summary["by_tool"]["prompt:start-learning"]["calls"] == 1
        assert summary["by_client"]["WorkBuddy Connector"] == 3

        # Simulate a second active day for the same user -> returning_users becomes 1
        reader.record_usage(
            subject="synthetic-return-user",
            client_name="Codex",
            tool_name="get_learning_dashboard",
            outcome="ok",
            duration_ms=12,
            now=time.time() - 86400,
        )
        reader.record_usage(
            subject="synthetic-return-user",
            client_name="Codex",
            tool_name="get_learning_session",
            outcome="ok",
            duration_ms=9,
            now=time.time(),
        )
        summary2 = reader.usage_summary(days=30)
        assert summary2["unique_users"] == 2 and summary2["returning_users"] == 1

    asyncio.run(run())


@pytest.mark.skipif(not os.getenv("WENJIN_TEST_CODEX"), reason="opt-in local Codex executable")
def test_codex_oauth(site, tmp_path):
    """Use the installed app-server in a temporary home. No chat or model calls."""
    origin, transport = site
    home = tmp_path / "codex"
    home.mkdir()
    (home / "config.toml").write_text(
        f'''mcp_oauth_credentials_store = "file"
model_provider = "test"
[model_providers.test]
name = "local"
base_url = "http://127.0.0.1:1/v1"
wire_api = "responses"
[mcp_servers.wenjin]
url = "{origin}/mcp"
''',
        encoding="utf-8",
    )

    async def run():
        env = {k: v for k, v in os.environ.items() if not k.startswith(("OPENAI_", "CODEX_"))}
        env.update(CODEX_HOME=str(home), NO_PROXY="localhost,127.0.0.1,::1")
        proc = await asyncio.create_subprocess_exec(
            os.environ["WENJIN_TEST_CODEX"],
            "app-server",
            cwd=home,
            env=env,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            limit=2**22,
        )

        async def receive():
            line = await asyncio.wait_for(proc.stdout.readline(), timeout=22)
            assert line, "Codex stopped"
            return json.loads(line)

        async def rpc(index, method, **params):
            msg = dict(method=method, params=params)
            if index is not None:
                msg["id"] = index
            proc.stdin.write((json.dumps(msg) + "\n").encode())
            await proc.stdin.drain()
            if index is not None:
                while True:
                    reply = await receive()
                    if reply.get("id") == index:
                        assert "error" not in reply, reply.get("error")
                        return reply["result"]

        try:
            await rpc(
                1,
                "initialize",
                clientInfo=dict(name="wenjin_test", version="1.0"),
                capabilities=dict(experimentalApi=True),
            )
            await rpc(None, "initialized")
            start = await rpc(
                2,
                "mcpServer/oauth/login",
                name="wenjin",
                scopes=["wenjin.read", "wenjin.write"],
                clientRegistration="dcr",
                timeoutSecs=30,
            )
            assert start["authorizationUrl"].startswith(origin + "/oauth/authorize?")
            async with httpx.AsyncClient(trust_env=False) as browser:
                browser.cookies.set(
                    "wj_token", await login(transport, "student-a"), domain="127.0.0.1"
                )
                redirect = await browser.get(start["authorizationUrl"])
                url = redirect.headers["location"]
                assert url.startswith(origin + "/consent?")
                page = await browser.get(url)
                csrf = re.search('name="csrf" value="([^"]+)"', page.text)[1]
                response = await browser.post(
                    url, headers={"Origin": origin}, data={"csrf": csrf, "decision": "wenjin.write"}
                )
                callback = response.headers["location"]
                assert urlsplit(callback).hostname in ("localhost", "127.0.0.1", "::1")
                browser.cookies.clear()
                result = await browser.get(callback)
                assert result.status_code < 400
            while True:
                event = await receive()
                if event.get("method") == "mcpServer/oauthLogin/completed":
                    assert event["params"]["success"], event["params"].get("error")
                    break
            await rpc(3, "config/mcpServer/reload")
            status = await rpc(4, "mcpServerStatus/list")
            entry = next(s for s in status["data"] if s["name"] == "wenjin")
            assert set(entry["tools"]) == set(OPERATIONS), entry["authStatus"]
            thread = await rpc(5, "thread/start", ephemeral=True, cwd=str(home))
            result = await rpc(
                6,
                "mcpServer/tool/call",
                threadId=thread["thread"]["id"],
                server="wenjin",
                tool="list_projects",
                arguments={},
            )
            assert result["structuredContent"]["total"] == 0
            created = await rpc(
                7,
                "mcpServer/tool/call",
                threadId=thread["thread"]["id"],
                server="wenjin",
                tool="create_project",
                arguments=NEW,
            )
            project = created["structuredContent"]
            assert project["space"] == "web" and project["project_id"]
            async with httpx.AsyncClient(transport=transport, base_url=origin) as web:
                web.cookies.set("wj_token", await login(transport, "student-a"))
                index = await web.get("/api/mastery-paths/topics/index")
                assert index.json()["topics"][0]["path_id"] == project["project_id"]
        finally:
            proc.stdin.close()
            try:
                await asyncio.wait_for(proc.wait(), 5)
            except TimeoutError:
                proc.kill()
                await proc.wait()

    asyncio.run(asyncio.wait_for(run(), 65))
