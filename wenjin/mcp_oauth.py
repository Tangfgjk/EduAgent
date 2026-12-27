"""Single-process OAuth grants for the Wenjin MCP gateway. No persistent credentials."""

from __future__ import annotations

from dataclasses import dataclass, field
import re
import secrets
import time
from urllib.parse import urlsplit

from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    AuthorizeError,
    RefreshToken,
    RegistrationError,
    TokenError,
    construct_redirect_uri,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken

READ = "wenjin.read"
WRITE = "wenjin.write"
SCOPES = [READ, WRITE]
ACCESS_SECONDS = 900
GRANT_SECONDS = 8 * 3600


@dataclass
class Approval:
    client: OAuthClientInformationFull
    params: AuthorizationParams
    scopes: list[str]
    expires_at: float
    csrf: str = field(default="", repr=False)
    account: str = ""


@dataclass
class Grant:
    access: AccessToken
    refresh: RefreshToken
    session: str = field(repr=False)


class Grants:
    """One event loop. Consume codes and rotate pairs without an intervening await."""

    def __init__(self, issuer: str, callbacks: set[str], *, workbuddy=False, loopback=False):
        self.issuer = issuer
        self.resource = issuer + "/mcp"
        self.callbacks = callbacks
        self.workbuddy = workbuddy
        self.loopback = loopback or urlsplit(issuer).scheme == "http"
        self.clients: dict[str, OAuthClientInformationFull] = {}
        self.pending: dict[str, Approval] = {}
        self.codes: dict[str, tuple[AuthorizationCode, str]] = {}
        self.access: dict[str, Grant] = {}
        self.refresh: dict[str, Grant] = {}

    def allowed_callback(self, uri, name):
        parsed = urlsplit(uri)
        if parsed.username is not None or parsed.fragment:
            return False
        if self.workbuddy and name in ("WorkBuddy Connector", "CodeBuddy"):
            host = parsed.hostname or ""
            if (
                parsed.scheme == "https"
                and parsed.port in (None, 443)
                and (
                    host.endswith((".workbuddy.cn", ".codebuddy.cn", ".workbuddy.ai"))
                    or host in ("copilot.tencent.com", "staging-codebuddy.tencent.com")
                )
            ):
                return True
        return uri in self.callbacks or (
            self.loopback
            and parsed.scheme == "http"
            and parsed.hostname in ("127.0.0.1", "localhost", "::1")
            and parsed.port
            and parsed.username is None
            and parsed.password is None
            and re.fullmatch(r"/callback(?:/[a-zA-Z0-9_-]{1,128})?", parsed.path) is not None
            and not parsed.fragment
            and not parsed.query
        )

    def expire(self):
        now = time.time()
        for key, request in list(self.pending.items()):
            if request.expires_at <= now:
                del self.pending[key]
        for key, (code, _) in list(self.codes.items()):
            if code.expires_at <= now:
                del self.codes[key]
        for grant in list(self.refresh.values()):
            if grant.refresh.expires_at <= now:
                self.drop(grant)
        for key, client in list(self.clients.items()):
            if client.client_id_issued_at + 86400 <= now:
                del self.clients[key]

    async def register_client(self, client_info):
        self.expire()
        if client_info.token_endpoint_auth_method not in (
            "none",
            "client_secret_post",
            "client_secret_basic",
        ):
            raise RegistrationError("invalid_client_metadata", "Unsupported authentication method")
        if not client_info.redirect_uris or not all(
            self.allowed_callback(str(uri), client_info.client_name)
            for uri in client_info.redirect_uris
        ):
            raise RegistrationError("invalid_redirect_uri", "Use an approved callback URI")
        if len(self.clients) >= 1024:
            raise RegistrationError("invalid_client_metadata", "Registration limit reached")
        self.clients[client_info.client_id] = client_info

    async def get_client(self, client_id):
        self.expire()
        return self.clients.get(client_id)

    async def authorize(self, client, params):
        scopes = params.scopes if params.scopes is not None else [READ]
        if READ not in scopes or not set(scopes) <= set((client.scope or "").split()):
            raise AuthorizeError("invalid_scope", "wenjin.read is required")
        if params.resource not in (None, self.resource) or not re.fullmatch(
            r"[a-zA-Z0-9_-]{43}", params.code_challenge
        ):
            raise AuthorizeError("invalid_request", "Invalid resource or PKCE challenge")
        if (
            not params.state
            or len(params.state) > 2048
            or not params.redirect_uri_provided_explicitly
        ):
            raise AuthorizeError("invalid_request", "state and redirect_uri are required")
        self.expire()
        if len(self.pending) >= 512:
            raise AuthorizeError("temporarily_unavailable")
        ticket = secrets.token_urlsafe(32)
        self.pending[ticket] = Approval(client, params, scopes, time.time() + 300)
        return f"{self.issuer}/consent?ticket={ticket}"

    def finish(self, ticket, request, session, decision):
        if self.pending.pop(ticket, None) is not request or request.expires_at <= time.time():
            raise ValueError("Expired request")
        params = request.params
        redirect = str(params.redirect_uri)
        if decision == "deny":
            return construct_redirect_uri(redirect, error="access_denied", state=params.state)
        if decision not in request.scopes or len(self.codes) >= 512:
            raise ValueError("Invalid decision")
        code = AuthorizationCode(
            code=secrets.token_urlsafe(32),
            client_id=request.client.client_id,
            scopes=SCOPES if decision == WRITE else [READ],
            expires_at=time.time() + 60,
            code_challenge=params.code_challenge,
            redirect_uri=params.redirect_uri,
            redirect_uri_provided_explicitly=True,
            resource=self.resource,
            subject=request.account,
        )
        self.codes[code.code] = (code, session)
        return construct_redirect_uri(redirect, code=code.code, state=params.state)

    async def load_authorization_code(self, client, authorization_code):
        self.expire()
        item = self.codes.get(authorization_code)
        return item[0] if item and item[0].client_id == client.client_id else None

    def issue(self, client, subject, scopes, session, deadline):
        now = int(time.time())
        if deadline <= now or READ not in scopes or len(self.refresh) >= 2048:
            raise TokenError("invalid_grant", "Reauthorize the connection")
        details = dict(
            client_id=client.client_id, subject=subject, scopes=scopes, resource=self.resource
        )
        access = AccessToken(
            token=secrets.token_urlsafe(32),
            expires_at=min(deadline, now + ACCESS_SECONDS),
            **details,
        )
        refresh = RefreshToken(token=secrets.token_urlsafe(32), expires_at=deadline, **details)
        grant = Grant(access, refresh, session)
        self.access[access.token] = self.refresh[refresh.token] = grant
        return OAuthToken(
            access_token=access.token,
            expires_in=access.expires_at - now,
            refresh_token=refresh.token,
            scope=" ".join(scopes),
        )

    async def exchange_authorization_code(self, client, authorization_code):
        item = self.codes.pop(authorization_code.code, None)
        if (
            not item
            or item[0] is not authorization_code
            or authorization_code.expires_at <= time.time()
        ):
            raise TokenError("invalid_grant", "Code expired or already used")
        return self.issue(
            client,
            authorization_code.subject,
            authorization_code.scopes,
            item[1],
            int(time.time()) + GRANT_SECONDS,
        )

    async def load_access_token(self, token):
        grant = self.access.get(token)
        if grant and grant.access.expires_at > time.time():
            return grant.access
        return None

    async def load_refresh_token(self, client, refresh_token):
        grant = self.refresh.get(refresh_token)
        if (
            grant
            and grant.refresh.client_id == client.client_id
            and grant.refresh.expires_at > time.time()
        ):
            return grant.refresh
        return None

    def drop(self, grant):
        self.access.pop(grant.access.token, None)
        self.refresh.pop(grant.refresh.token, None)

    async def exchange_refresh_token(self, client, refresh_token, scopes):
        grant = self.refresh.get(refresh_token.token)
        if not grant or grant.refresh is not refresh_token:
            raise TokenError("invalid_grant", "Refresh token already used")
        if READ not in scopes or not set(scopes).issubset(refresh_token.scopes):
            raise TokenError("invalid_scope", "Scope exceeds the original authorization")
        self.drop(grant)
        return self.issue(
            client, refresh_token.subject, scopes, grant.session, refresh_token.expires_at
        )

    async def revoke_token(self, token):
        grant = self.refresh.get(token.token) or self.access.get(token.token)
        if grant:
            self.drop(grant)
