"""OAuth grants for the Wenjin MCP gateway, with optional SQLite persistence."""

from __future__ import annotations

import base64
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import stat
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
CLIENT_SECONDS = 86400
USAGE_RETENTION_DAYS = 90
_SAFE_TOOL_RE = re.compile(r"^[a-z0-9:_-]{1,64}$")
_VALID_OUTCOMES = frozenset({"ok", "error", "denied"})


def _token_hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _usage_bucket(key: bytes, subject: str) -> str:
    """One-way keyed pseudonymous user bucket for DAU/retention without storing user IDs."""
    return hmac.new(key, b"wenjin-mcp-usage:user:v1:" + subject.encode("utf-8"), hashlib.sha256).hexdigest()[:16]


def _sanitize_tool_name(name: str) -> str:
    cleaned = name.strip().lower()
    return cleaned if _SAFE_TOOL_RE.fullmatch(cleaned) else "unknown"


def _summarize_usage_rows(rows: list[dict], *, days: int, persistent: bool) -> dict:
    total = len(rows)
    ok_calls = sum(1 for r in rows if r["outcome"] == "ok")
    error_calls = sum(1 for r in rows if r["outcome"] == "error")
    denied_calls = sum(1 for r in rows if r["outcome"] == "denied")

    user_days: dict[str, set[str]] = {}
    tool_stats: dict[str, dict[str, int]] = {}
    client_counts: dict[str, int] = {}
    day_stats: dict[str, dict] = {}

    for row in rows:
        day = row["day"]
        bucket = row["user_bucket"]
        tool = row["tool_name"]
        client = row["client_name"]
        outcome = row["outcome"]
        dur = max(0, int(row["duration_ms"]))

        user_days.setdefault(bucket, set()).add(day)
        client_counts[client] = client_counts.get(client, 0) + 1

        ts = tool_stats.setdefault(tool, {"calls": 0, "ok": 0, "errors": 0, "total_ms": 0})
        ts["calls"] += 1
        if outcome == "ok":
            ts["ok"] += 1
        else:
            ts["errors"] += 1
        ts["total_ms"] += dur

        ds = day_stats.setdefault(day, {"calls": 0, "users": set()})
        ds["calls"] += 1
        ds["users"].add(bucket)

    by_tool = {
        name: {
            "calls": item["calls"],
            "ok": item["ok"],
            "errors": item["errors"],
            "avg_ms": round(item["total_ms"] / item["calls"], 1) if item["calls"] else 0.0,
        }
        for name, item in sorted(tool_stats.items(), key=lambda kv: (-kv[1]["calls"], kv[0]))
    }
    by_day = [
        {"day": day, "calls": item["calls"], "unique_users": len(item["users"])}
        for day, item in sorted(day_stats.items())
    ]
    return {
        "window_days": days,
        "persistent": persistent,
        "total_calls": total,
        "ok_calls": ok_calls,
        "error_calls": error_calls,
        "denied_calls": denied_calls,
        "unique_users": len(user_days),
        "returning_users": sum(1 for active_days in user_days.values() if len(active_days) >= 2),
        "by_tool": by_tool,
        "by_client": dict(sorted(client_counts.items(), key=lambda kv: (-kv[1], kv[0]))),
        "by_day": by_day,
    }


class _SecretBox:
    """Encrypt-then-MAC session wrapper using stdlib HMAC-SHA256 CTR."""

    def __init__(self, master_key: bytes):
        self._enc = hmac.new(master_key, b"wenjin-mcp-oauth:enc:v1", hashlib.sha256).digest()
        self._mac = hmac.new(master_key, b"wenjin-mcp-oauth:mac:v1", hashlib.sha256).digest()

    def _keystream(self, nonce: bytes, length: int) -> bytes:
        blocks = []
        counter = 0
        while counter * 32 < length:
            blocks.append(
                hmac.new(
                    self._enc, nonce + counter.to_bytes(4, "big"), hashlib.sha256
                ).digest()
            )
            counter += 1
        return b"".join(blocks)[:length]

    def seal(self, plaintext: str) -> str:
        raw = plaintext.encode("utf-8")
        nonce = secrets.token_bytes(16)
        stream = self._keystream(nonce, len(raw))
        ciphertext = bytes(a ^ b for a, b in zip(raw, stream, strict=True))
        tag = hmac.new(self._mac, b"v1" + nonce + ciphertext, hashlib.sha256).digest()
        return "v1:" + base64.urlsafe_b64encode(nonce + ciphertext + tag).decode("ascii")

    def open(self, token: str) -> str | None:
        if not token.startswith("v1:"):
            return None
        try:
            blob = base64.urlsafe_b64decode(token[3:].encode("ascii"))
        except Exception:
            return None
        if len(blob) < 48:
            return None
        nonce, ciphertext, tag = blob[:16], blob[16:-32], blob[-32:]
        expected = hmac.new(self._mac, b"v1" + nonce + ciphertext, hashlib.sha256).digest()
        if not hmac.compare_digest(expected, tag):
            return None
        stream = self._keystream(nonce, len(ciphertext))
        try:
            return bytes(a ^ b for a, b in zip(ciphertext, stream, strict=True)).decode("utf-8")
        except UnicodeDecodeError:
            return None


def _load_or_create_key(db_path: Path, state_key: str | None) -> bytes:
    if state_key:
        return hashlib.sha256(state_key.encode("utf-8")).digest()
    key_file = db_path.with_suffix(db_path.suffix + ".key")
    if key_file.exists():
        raw = key_file.read_bytes()
        if len(raw) == 32:
            return raw
    key = secrets.token_bytes(32)
    key_file.parent.mkdir(parents=True, exist_ok=True)
    key_file.write_bytes(key)
    try:
        os.chmod(key_file, stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        pass
    return key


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
    grant_id: str
    client_name: str
    created_at: int
    access: AccessToken
    refresh: RefreshToken
    session: str = field(repr=False)


class _GrantStore:
    """SQLite persistence for registered OAuth clients and active grants."""

    def __init__(self, path: Path, state_key: str | None = None):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.path.parent, stat.S_IRWXU)
        except OSError:
            pass
        master = _load_or_create_key(self.path, state_key)
        self._usage_key = hmac.new(master, b"wenjin-mcp-oauth:usage:v1", hashlib.sha256).digest()
        self._box = _SecretBox(master)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=5)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS oauth_clients (
                    client_id TEXT PRIMARY KEY,
                    issued_at REAL NOT NULL,
                    body TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS oauth_grants (
                    grant_id TEXT PRIMARY KEY,
                    client_id TEXT NOT NULL,
                    client_name TEXT NOT NULL,
                    subject TEXT NOT NULL,
                    scopes TEXT NOT NULL,
                    resource TEXT NOT NULL,
                    access_hash TEXT UNIQUE NOT NULL,
                    access_expires_at INTEGER NOT NULL,
                    refresh_hash TEXT UNIQUE NOT NULL,
                    refresh_expires_at INTEGER NOT NULL,
                    created_at INTEGER NOT NULL,
                    session_enc TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_oauth_grants_subject
                    ON oauth_grants(subject);
                CREATE INDEX IF NOT EXISTS idx_oauth_grants_refresh_exp
                    ON oauth_grants(refresh_expires_at);
                CREATE TABLE IF NOT EXISTS mcp_usage_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts INTEGER NOT NULL,
                    day TEXT NOT NULL,
                    user_bucket TEXT NOT NULL,
                    client_name TEXT NOT NULL,
                    tool_name TEXT NOT NULL,
                    outcome TEXT NOT NULL,
                    duration_ms INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_mcp_usage_day
                    ON mcp_usage_events(day);
                CREATE INDEX IF NOT EXISTS idx_mcp_usage_ts
                    ON mcp_usage_events(ts);
                """
            )
        try:
            os.chmod(self.path, stat.S_IRUSR | stat.S_IWUSR)
        except OSError:
            pass

    def save_client(self, client: OAuthClientInformationFull) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO oauth_clients (client_id, issued_at, body) VALUES (?, ?, ?)",
                (
                    client.client_id,
                    float(client.client_id_issued_at or time.time()),
                    client.model_dump_json(),
                ),
            )

    def load_client(self, client_id: str, now: float) -> OAuthClientInformationFull | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT issued_at, body FROM oauth_clients WHERE client_id = ?",
                (client_id,),
            ).fetchone()
            if not row or row["issued_at"] + CLIENT_SECONDS <= now:
                return None
            return OAuthClientInformationFull.model_validate_json(row["body"])

    def count_clients(self, now: float) -> int:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM oauth_clients WHERE issued_at + ? > ?",
                (CLIENT_SECONDS, now),
            ).fetchone()
            return int(row["n"])

    def save_grant(self, grant: Grant) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO oauth_grants (
                    grant_id, client_id, client_name, subject, scopes, resource,
                    access_hash, access_expires_at, refresh_hash, refresh_expires_at,
                    created_at, session_enc
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    grant.grant_id,
                    grant.access.client_id,
                    grant.client_name,
                    grant.access.subject,
                    json.dumps(grant.access.scopes),
                    grant.access.resource or "",
                    _token_hash(grant.access.token),
                    int(grant.access.expires_at or 0),
                    _token_hash(grant.refresh.token),
                    int(grant.refresh.expires_at or 0),
                    grant.created_at,
                    self._box.seal(grant.session),
                ),
            )

    def _hydrate(self, row: sqlite3.Row, *, access_token: str = "", refresh_token: str = "") -> Grant | None:
        session = self._box.open(row["session_enc"])
        if session is None:
            return None
        scopes = json.loads(row["scopes"])
        details = dict(
            client_id=row["client_id"],
            subject=row["subject"],
            scopes=scopes,
            resource=row["resource"],
        )
        access = AccessToken(
            token=access_token or row["access_hash"],
            expires_at=int(row["access_expires_at"]),
            **details,
        )
        refresh = RefreshToken(
            token=refresh_token or row["refresh_hash"],
            expires_at=int(row["refresh_expires_at"]),
            **details,
        )
        return Grant(
            grant_id=row["grant_id"],
            client_name=row["client_name"],
            created_at=int(row["created_at"]),
            access=access,
            refresh=refresh,
            session=session,
        )

    def find_by_access(self, token: str) -> Grant | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM oauth_grants WHERE access_hash = ?", (_token_hash(token),)
            ).fetchone()
            return self._hydrate(row, access_token=token) if row else None

    def find_by_refresh(self, token: str) -> Grant | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM oauth_grants WHERE refresh_hash = ?", (_token_hash(token),)
            ).fetchone()
            return self._hydrate(row, refresh_token=token) if row else None

    def count_grants(self, now: float) -> int:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM oauth_grants WHERE refresh_expires_at > ?", (now,)
            ).fetchone()
            return int(row["n"])

    def delete_grant(self, grant_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM oauth_grants WHERE grant_id = ?", (grant_id,))
            return cur.rowcount > 0

    def delete_grant_for_subject(self, subject: str, grant_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM oauth_grants WHERE grant_id = ? AND subject = ?",
                (grant_id, subject),
            )
            return cur.rowcount > 0

    def delete_all_for_subject(self, subject: str) -> int:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM oauth_grants WHERE subject = ?", (subject,))
            return cur.rowcount

    def list_for_subject(self, subject: str, now: float) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT grant_id, client_id, client_name, scopes, created_at, refresh_expires_at
                FROM oauth_grants
                WHERE subject = ? AND refresh_expires_at > ?
                ORDER BY created_at DESC
                """,
                (subject, now),
            ).fetchall()
            return [
                {
                    "grant_id": r["grant_id"],
                    "client_id": r["client_id"],
                    "client_name": r["client_name"],
                    "scopes": json.loads(r["scopes"]),
                    "created_at": int(r["created_at"]),
                    "expires_at": int(r["refresh_expires_at"]),
                }
                for r in rows
            ]

    def record_usage(
        self,
        *,
        ts: int,
        day: str,
        user_bucket: str,
        client_name: str,
        tool_name: str,
        outcome: str,
        duration_ms: int,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO mcp_usage_events (
                    ts, day, user_bucket, client_name, tool_name, outcome, duration_ms
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (ts, day, user_bucket, client_name, tool_name, outcome, duration_ms),
            )

    def load_usage(self, since_ts: int) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT ts, day, user_bucket, client_name, tool_name, outcome, duration_ms
                FROM mcp_usage_events
                WHERE ts >= ?
                ORDER BY ts ASC
                """,
                (since_ts,),
            ).fetchall()
            return [dict(r) for r in rows]

    def expire(self, now: float) -> None:
        cutoff_usage = int(now) - USAGE_RETENTION_DAYS * 86400
        with self._connect() as conn:
            conn.execute("DELETE FROM oauth_grants WHERE refresh_expires_at <= ?", (now,))
            conn.execute("DELETE FROM oauth_clients WHERE issued_at + ? <= ?", (CLIENT_SECONDS, now))
            conn.execute("DELETE FROM mcp_usage_events WHERE ts < ?", (cutoff_usage,))


class Grants:
    """OAuth state manager. Supports in-memory mode or persistent SQLite backing."""

    def __init__(
        self,
        issuer: str,
        callbacks: set[str],
        *,
        workbuddy: bool = False,
        loopback: bool = False,
        state_db: Path | str | None = None,
        state_key: str | None = None,
    ):
        self.issuer = issuer
        self.resource = issuer + "/mcp"
        self.callbacks = callbacks
        self.workbuddy = workbuddy
        self.loopback = loopback or urlsplit(issuer).scheme == "http"
        self._store = _GrantStore(Path(state_db), state_key=state_key) if state_db else None
        self._usage_key = self._store._usage_key if self._store else secrets.token_bytes(32)
        self._memory_usage: list[dict] = []
        self.clients: dict[str, OAuthClientInformationFull] = {}
        self.pending: dict[str, Approval] = {}
        self.codes: dict[str, tuple[AuthorizationCode, str]] = {}
        self.access: dict[str, Grant] = {}
        self.refresh: dict[str, Grant] = {}

    @property
    def persistent(self) -> bool:
        return self._store is not None

    def storage_ready(self) -> bool:
        """Probe existing tables without creating an empty DB after a lost mount."""
        if not self._store:
            return True
        uri = self._store.path.resolve().as_uri() + "?mode=rw"
        try:
            conn = sqlite3.connect(uri, uri=True, timeout=0.25)
            try:
                conn.execute("BEGIN IMMEDIATE")
                for table in ("oauth_clients", "oauth_grants"):
                    conn.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone()
            finally:
                conn.close()
        except sqlite3.Error:
            return False
        return True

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
                self._evict_memory(grant)
        for key, client in list(self.clients.items()):
            if (client.client_id_issued_at or 0) + CLIENT_SECONDS <= now:
                del self.clients[key]
        cutoff_usage = int(now) - USAGE_RETENTION_DAYS * 86400
        if self._memory_usage:
            self._memory_usage = [row for row in self._memory_usage if row["ts"] >= cutoff_usage]
        if self._store:
            self._store.expire(now)

    def record_usage(
        self,
        *,
        subject: str,
        client_name: str,
        tool_name: str,
        outcome: str,
        duration_ms: int,
        now: float | None = None,
    ) -> None:
        """Store privacy-safe anonymous tool usage without prompts, arguments, or raw user IDs."""
        ts = int(time.time() if now is None else now)
        day = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")
        row = {
            "ts": ts,
            "day": day,
            "user_bucket": _usage_bucket(self._usage_key, subject),
            "client_name": (client_name or "unknown").strip()[:64] or "unknown",
            "tool_name": _sanitize_tool_name(tool_name),
            "outcome": outcome if outcome in _VALID_OUTCOMES else "error",
            "duration_ms": max(0, int(duration_ms)),
        }
        if self._store:
            self._store.record_usage(**row)
        else:
            self._memory_usage.append(row)
            if len(self._memory_usage) > 10_000:
                self._memory_usage = self._memory_usage[-10_000:]

    def usage_summary(self, *, days: int = 30, now: float | None = None) -> dict:
        window = max(1, min(int(days), USAGE_RETENTION_DAYS))
        since_ts = int(time.time() if now is None else now) - window * 86400
        if self._store:
            rows = self._store.load_usage(since_ts)
        else:
            rows = [row for row in self._memory_usage if row["ts"] >= since_ts]
        return _summarize_usage_rows(rows, days=window, persistent=self.persistent)

    def _evict_memory(self, grant: Grant) -> None:
        for k, g in list(self.access.items()):
            if g.grant_id == grant.grant_id:
                del self.access[k]
        for k, g in list(self.refresh.items()):
            if g.grant_id == grant.grant_id:
                del self.refresh[k]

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
        count = self._store.count_clients(time.time()) if self._store else len(self.clients)
        if count >= 1024:
            raise RegistrationError("invalid_client_metadata", "Registration limit reached")
        self.clients[client_info.client_id] = client_info
        if self._store:
            self._store.save_client(client_info)

    async def get_client(self, client_id):
        self.expire()
        client = self.clients.get(client_id)
        if client is not None:
            return client
        if self._store:
            client = self._store.load_client(client_id, time.time())
            if client is not None:
                self.clients[client_id] = client
            return client
        return None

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
        count = self._store.count_grants(now) if self._store else len(self.refresh)
        if deadline <= now or READ not in scopes or count >= 2048:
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
        grant = Grant(
            grant_id="grant_" + secrets.token_urlsafe(12),
            client_name=(client.client_name or "未命名客户端")[:120],
            created_at=now,
            access=access,
            refresh=refresh,
            session=session,
        )
        self.access[access.token] = self.refresh[refresh.token] = grant
        if self._store:
            self._store.save_grant(grant)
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

    def lookup_access(self, token: str) -> Grant | None:
        grant = self.access.get(token)
        if grant is None and self._store:
            grant = self._store.find_by_access(token)
        return grant

    def lookup_refresh(self, token: str) -> Grant | None:
        grant = self.refresh.get(token)
        if grant is None and self._store:
            grant = self._store.find_by_refresh(token)
        return grant

    def lookup_token(self, token: str) -> Grant | None:
        return self.lookup_access(token) or self.lookup_refresh(token)

    async def load_access_token(self, token):
        grant = self.lookup_access(token)
        if grant and grant.access.expires_at > time.time():
            return grant.access
        return None

    async def load_refresh_token(self, client, refresh_token):
        grant = self.lookup_refresh(refresh_token)
        if (
            grant
            and grant.refresh.client_id == client.client_id
            and grant.refresh.expires_at > time.time()
        ):
            return grant.refresh
        return None

    def drop(self, grant: Grant):
        self._evict_memory(grant)
        if self._store:
            self._store.delete_grant(grant.grant_id)

    async def exchange_refresh_token(self, client, refresh_token, scopes):
        grant = self.lookup_refresh(refresh_token.token)
        if not grant or grant.refresh.token != refresh_token.token:
            raise TokenError("invalid_grant", "Refresh token already used")
        if READ not in scopes or not set(scopes).issubset(refresh_token.scopes):
            raise TokenError("invalid_scope", "Scope exceeds the original authorization")
        self.drop(grant)
        return self.issue(
            client, refresh_token.subject, scopes, grant.session, refresh_token.expires_at
        )

    async def revoke_token(self, token):
        grant = self.lookup_token(token.token)
        if grant:
            self.drop(grant)

    def list_grants_for_subject(self, subject: str) -> list[dict]:
        self.expire()
        now = time.time()
        if self._store:
            return self._store.list_for_subject(subject, now)
        seen = {}
        for grant in self.refresh.values():
            if grant.access.subject == subject and grant.refresh.expires_at > now:
                seen[grant.grant_id] = {
                    "grant_id": grant.grant_id,
                    "client_id": grant.access.client_id,
                    "client_name": grant.client_name,
                    "scopes": list(grant.access.scopes),
                    "created_at": grant.created_at,
                    "expires_at": int(grant.refresh.expires_at),
                }
        return sorted(seen.values(), key=lambda item: item["created_at"], reverse=True)

    def revoke_grant_for_subject(self, subject: str, grant_id: str) -> bool:
        removed = False
        for grant in list(self.refresh.values()):
            if grant.grant_id == grant_id and grant.access.subject == subject:
                self._evict_memory(grant)
                removed = True
        if self._store:
            removed = self._store.delete_grant_for_subject(subject, grant_id) or removed
        return removed

    def revoke_all_for_subject(self, subject: str) -> int:
        count = 0
        for grant in list(self.refresh.values()):
            if grant.access.subject == subject:
                self._evict_memory(grant)
                count += 1
        if self._store:
            db_count = self._store.delete_all_for_subject(subject)
            count = max(count, db_count)
        return count
