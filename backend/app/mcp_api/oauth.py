"""OAuth 2.1 authorization server for the /mcp endpoint (so claude.ai custom connectors can connect).

Built on the pinned `mcp` SDK (1.30): its handlers do the protocol work (dynamic client registration, /authorize parameter and PKCE
validation, /token) and this module supplies the storage (`TrialSightOAuthProvider`, Postgres through SQLAlchemy), a custom revoke
endpoint, and the consent hand-off.

Consent hand-off: the web app keeps the user's JWT in the browser, so the consent page is a route of the web app, not a page of the
API. /oauth/authorize validates the request, stores it (oauth_pending) and redirects the browser to `<frontend>/oauth/consent?req=ID`.
There the signed-in user sees the client and approves or denies through two JWT-authenticated JSON endpoints
(GET /oauth/consent/info, POST /oauth/consent/decision; see app/api/routes/connect.py). Approval creates a 60 s single-use code and
returns the client's redirect URL. Because those calls carry a bearer token (not a cookie) they are not exposed to CSRF.

Mounted at /oauth:  /oauth/authorize  /oauth/token  /oauth/register  /oauth/revoke
Discovery documents are served at /.well-known/... by app.main using the helpers here.
Tokens, refresh tokens and authorization codes are stored only as SHA-256 hashes.
Not supported by SDK 1.30: Client ID Metadata Documents (clients must register dynamically).
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import logging
import secrets
import time
import uuid
from collections.abc import Iterator, Mapping
from datetime import UTC, datetime, timedelta
from urllib.parse import urlparse

from mcp.server.auth.handlers.authorize import AuthorizationHandler
from mcp.server.auth.middleware.client_auth import AuthenticationError, ClientAuthenticator
from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    RefreshToken,
    RegistrationError,
    TokenError,
    construct_redirect_uri,
)
from mcp.server.auth.routes import cors_middleware, create_auth_routes
from mcp.server.auth.settings import ClientRegistrationOptions, RevocationOptions
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from pydantic import AnyHttpUrl, AnyUrl
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route
from starlette.types import ASGIApp, Receive, Scope, Send

from app.core.config import get_settings
from app.core.db import new_session
from app.core.errors import RateLimitedError
from app.core.rate_limit import limiter
from app.mcp_api.keys import hash_token
from app.models.orm import OAuthClient, OAuthCode, OAuthPending
from app.models.orm import OAuthToken as TokenRow

logger = logging.getLogger("app.oauth")

SCOPE = "mcp"
ACCESS_TTL = 3600
REFRESH_TTL = 30 * 86400
CODE_TTL = 60
PENDING_TTL = 600
ISSUER_PATH = "/oauth"
MCP_PATH = "/mcp"
MAX_REDIRECT_URIS = 10
ACCESS_PREFIX = "tsat_"
REFRESH_PREFIX = "tsrt_"
CODE_PREFIX = "tsac_"


# ---- Pure helpers (no database) -------------------------------------------------

def new_token(prefix: str) -> str:
    return prefix + secrets.token_urlsafe(32)


def verify_pkce(code_verifier: str, code_challenge: str) -> bool:
    """RFC 7636 S256: BASE64URL(SHA256(verifier)) == challenge. Rejects malformed verifiers."""
    if not (43 <= len(code_verifier) <= 128) or not all(c.isascii() and (c.isalnum() or c in "-._~") for c in code_verifier):
        return False
    digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
    expected = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    return hmac.compare_digest(expected, code_challenge)


def redirect_uri_allowed(uri: str) -> bool:
    """https only, or http on a loopback host (any port) for native clients. No fragments, no credentials."""
    try:
        p = urlparse(uri)
        host = p.hostname
    except ValueError:
        return False
    if not host or p.fragment or p.username or p.password:
        return False
    if p.scheme == "https":
        return True
    return p.scheme == "http" and host in ("localhost", "127.0.0.1", "::1")


def is_expired(expires_at: float, now: float | None = None) -> bool:
    return expires_at <= (time.time() if now is None else now)


def public_origin(headers: Mapping[str, str], scheme: str = "http") -> str:
    """Public origin of this server: PUBLIC_BASE_URL if set, else from the request headers (honours X-Forwarded-Proto/Host)."""
    configured = get_settings().public_base_url.rstrip("/")
    if configured:
        return configured
    h = {k.lower(): v for k, v in headers.items()}
    proto = h.get("x-forwarded-proto", scheme).split(",")[0].strip() or scheme
    host = h.get("x-forwarded-host", h.get("host", "localhost")).split(",")[0].strip()
    return f"{proto}://{host}"


def resource_url(origin: str) -> str:
    return origin + MCP_PATH


def issuer_url(origin: str) -> str:
    return origin + ISSUER_PATH


def resource_matches(resource: str | None, origin: str) -> bool:
    """RFC 8707: a `resource` parameter, when given, must identify the /mcp endpoint."""
    if resource is None:
        return True
    return resource.rstrip("/") == resource_url(origin)


def resource_metadata_url(origin: str) -> str:
    return f"{origin}/.well-known/oauth-protected-resource{MCP_PATH}"


def authorization_server_metadata(origin: str) -> dict:
    iss = issuer_url(origin)
    return {
        "issuer": iss,
        "authorization_endpoint": f"{iss}/authorize",
        "token_endpoint": f"{iss}/token",
        "registration_endpoint": f"{iss}/register",
        "revocation_endpoint": f"{iss}/revoke",
        "scopes_supported": [SCOPE],
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "token_endpoint_auth_methods_supported": ["none", "client_secret_post", "client_secret_basic"],
        "revocation_endpoint_auth_methods_supported": ["none", "client_secret_post", "client_secret_basic"],
        "code_challenge_methods_supported": ["S256"],
        "client_id_metadata_document_supported": False,
    }


def protected_resource_metadata(origin: str) -> dict:
    return {
        "resource": resource_url(origin),
        "authorization_servers": [issuer_url(origin)],
        "scopes_supported": [SCOPE],
        "bearer_methods_supported": ["header"],
        "resource_name": "TrialSight",
    }


def client_ip(headers: Mapping[str, str], fallback: str = "unknown") -> str:
    h = {k.lower(): v for k, v in headers.items()}
    fwd = h.get("x-forwarded-for")
    return fwd.split(",")[0].strip() if fwd else fallback


class RateLimited:
    """ASGI wrapper that rejects POSTs over a per-IP limit with a JSON 429."""

    def __init__(self, app: ASGIApp, name: str, setting: str, window_seconds: int):
        self.app, self.name, self.setting, self.window = app, name, setting, window_seconds

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["method"] == "POST":
            headers = {k.decode("latin-1"): v.decode("latin-1") for k, v in scope["headers"]}
            ip = client_ip(headers, (scope.get("client") or ("unknown",))[0])
            try:
                limiter.check(self.name, ip, getattr(get_settings(), self.setting), self.window)
            except RateLimitedError as exc:
                resp = JSONResponse(
                    {"error": "temporarily_unavailable", "error_description": "Too many requests. Wait a minute and try again."},
                    status_code=429, headers={"Retry-After": str(exc.retry_after), "Cache-Control": "no-store"})
                await resp(scope, receive, send)
                return
        await self.app(scope, receive, send)


# ---- Storage (sync SQLAlchemy; the provider calls these through a thread pool) ------

@contextlib.contextmanager
def session() -> Iterator[Session]:
    db = new_session()
    try:
        yield db
    finally:
        db.close()


def _now() -> datetime:
    return datetime.now(UTC)


def save_client(info: OAuthClientInformationFull) -> None:
    with session() as db:
        # drop registrations that never led to a grant (dynamic registration is unauthenticated, so it must not accumulate rows)
        stale = _now() - timedelta(days=1)
        used = select(TokenRow.client_id).distinct()
        db.execute(delete(OAuthClient).where(OAuthClient.created_at < stale, OAuthClient.client_id.not_in(used)))
        db.add(OAuthClient(client_id=info.client_id or "", client_info=info.model_dump(mode="json")))
        db.commit()


def load_client(client_id: str) -> OAuthClientInformationFull | None:
    with session() as db:
        row = db.get(OAuthClient, client_id)
        return OAuthClientInformationFull.model_validate(row.client_info) if row else None


def save_pending(data: dict) -> str:
    req_id = secrets.token_urlsafe(24)
    with session() as db:
        db.execute(delete(OAuthPending).where(OAuthPending.expires_at < _now()))
        db.add(OAuthPending(id=req_id, data=data, expires_at=_now() + timedelta(seconds=PENDING_TTL)))
        db.commit()
    return req_id


def get_pending(req_id: str) -> dict | None:
    with session() as db:
        row = db.get(OAuthPending, req_id)
        return row.data if row and row.expires_at > _now() else None


def take_pending(req_id: str) -> dict | None:
    """Fetch and delete in one statement, so one authorization request is decided once."""
    with session() as db:
        row = db.execute(delete(OAuthPending).where(OAuthPending.id == req_id, OAuthPending.expires_at > _now())
                         .returning(OAuthPending.data)).first()
        db.commit()
        return row[0] if row else None


def create_code(user_id: uuid.UUID, pending: dict) -> str:
    code = new_token(CODE_PREFIX)
    with session() as db:
        db.execute(delete(OAuthCode).where(OAuthCode.expires_at < _now()))
        db.add(OAuthCode(code_hash=hash_token(code), user_id=user_id, data=pending, expires_at=_now() + timedelta(seconds=CODE_TTL)))
        db.commit()
    return code


def consume_code(code: str) -> dict | None:
    """Single use: the row is deleted whether or not the exchange then succeeds."""
    with session() as db:
        row = db.execute(delete(OAuthCode).where(OAuthCode.code_hash == hash_token(code))
                         .returning(OAuthCode.user_id, OAuthCode.data, OAuthCode.expires_at)).first()
        db.commit()
    if not row:
        return None
    return {"user_id": row[0], "data": row[1], "expires_at": row[2].timestamp()}


def issue_tokens(user_id: uuid.UUID, client_id: str, scope: str, resource: str | None,
                 family_id: str | None = None, rotate_refresh_hash: str | None = None) -> OAuthToken:
    """Create a new access/refresh pair. When rotating, the old pair is revoked atomically first."""
    access, refresh = new_token(ACCESS_PREFIX), new_token(REFRESH_PREFIX)
    now = _now()
    with session() as db:
        if rotate_refresh_hash is not None:
            res = db.execute(update(TokenRow).where(TokenRow.refresh_hash == rotate_refresh_hash, TokenRow.revoked_at.is_(None))
                             .values(revoked_at=now))
            if res.rowcount != 1:  # someone else already used this refresh token
                db.rollback()
                raise TokenError("invalid_grant", "refresh token is no longer valid")
        db.add(TokenRow(family_id=family_id or secrets.token_hex(16), access_hash=hash_token(access), refresh_hash=hash_token(refresh),
                        user_id=user_id, client_id=client_id, scope=scope, resource=resource,
                        access_expires_at=now + timedelta(seconds=ACCESS_TTL), refresh_expires_at=now + timedelta(seconds=REFRESH_TTL)))
        db.commit()
    return OAuthToken(access_token=access, token_type="Bearer", expires_in=ACCESS_TTL, scope=scope, refresh_token=refresh)


def lookup_access_token(token: str, touch: bool = True) -> dict | None:
    """Valid (unrevoked, unexpired) access token -> row info, else None."""
    with session() as db:
        row = db.scalar(select(TokenRow).where(TokenRow.access_hash == hash_token(token), TokenRow.revoked_at.is_(None),
                                               TokenRow.access_expires_at > _now()))
        if row is None:
            return None
        if touch:
            row.last_used_at = _now()
            db.commit()
        return {"id": row.id, "user_id": row.user_id, "client_id": row.client_id, "scope": row.scope, "resource": row.resource,
                "expires_at": int(row.access_expires_at.timestamp())}


def lookup_refresh_token(token: str) -> dict | None:
    """Valid refresh token -> row info. Presenting an already-revoked one revokes its whole family (reuse detection)."""
    with session() as db:
        row = db.scalar(select(TokenRow).where(TokenRow.refresh_hash == hash_token(token)))
        if row is None:
            return None
        if row.revoked_at is not None:
            db.execute(update(TokenRow).where(TokenRow.family_id == row.family_id, TokenRow.revoked_at.is_(None)).values(revoked_at=_now()))
            db.commit()
            return None
        if row.refresh_expires_at <= _now():
            return None
        return {"user_id": row.user_id, "client_id": row.client_id, "scope": row.scope, "resource": row.resource,
                "expires_at": int(row.refresh_expires_at.timestamp()), "family_id": row.family_id}


def revoke_by_token(token: str, client_id: str | None = None) -> None:
    """Revoke the token's whole family (access and refresh). With client_id, only if it belongs to that client."""
    h = hash_token(token)
    with session() as db:
        match = select(TokenRow.family_id).where((TokenRow.access_hash == h) | (TokenRow.refresh_hash == h))
        if client_id is not None:
            match = match.where(TokenRow.client_id == client_id)
        db.execute(update(TokenRow).where(TokenRow.revoked_at.is_(None), TokenRow.family_id.in_(match)).values(revoked_at=_now()))
        db.commit()


def list_grants(user_id: uuid.UUID) -> list[dict]:
    """Apps this user has connected (active refresh tokens), one entry per client."""
    with session() as db:
        rows = db.execute(
            select(TokenRow.client_id, func.min(TokenRow.created_at), func.max(TokenRow.last_used_at))
            .where(TokenRow.user_id == user_id, TokenRow.revoked_at.is_(None), TokenRow.refresh_expires_at > _now())
            .group_by(TokenRow.client_id).order_by(func.min(TokenRow.created_at).desc())).all()
        out = []
        for client_id, created, used in rows:
            client = db.get(OAuthClient, client_id)
            name = (client.client_info or {}).get("client_name") if client else None
            out.append({"client_id": client_id, "client_name": name or "Unnamed app",
                        "created_at": created.isoformat() if created else None, "last_used_at": used.isoformat() if used else None})
        return out


def revoke_grant(user_id: uuid.UUID, client_id: str) -> bool:
    with session() as db:
        res = db.execute(delete(TokenRow).where(TokenRow.user_id == user_id, TokenRow.client_id == client_id))
        db.commit()
        return (res.rowcount or 0) > 0


# ---- SDK provider --------------------------------------------------------------------

class TrialSightOAuthProvider:
    """OAuthAuthorizationServerProvider backed by Postgres."""

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        return await run_in_threadpool(load_client, client_id)

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        uris = [str(u) for u in (client_info.redirect_uris or [])]
        if not uris or len(uris) > MAX_REDIRECT_URIS:
            raise RegistrationError("invalid_redirect_uri", f"Provide 1 to {MAX_REDIRECT_URIS} redirect_uris.")
        for u in uris:
            if not redirect_uri_allowed(u):
                raise RegistrationError(
                    "invalid_redirect_uri", "redirect_uris must use https, or http on localhost or 127.0.0.1, with no fragment.")
        if client_info.client_name:
            client_info.client_name = client_info.client_name.strip()[:100] or None
        client_info.scope = SCOPE
        await run_in_threadpool(save_client, client_info)

    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        """Called by the SDK once client, redirect_uri and PKCE parameters are validated. Stores the request and returns the
        URL of the web app's consent page."""
        req_id = await run_in_threadpool(save_pending, {
            "client_id": client.client_id,
            "redirect_uri": str(params.redirect_uri),
            "redirect_explicit": params.redirect_uri_provided_explicitly,
            "state": params.state,
            "code_challenge": params.code_challenge,
            "resource": params.resource,
        })
        return f"{get_settings().consent_base_url}/oauth/consent?req={req_id}"

    async def load_authorization_code(self, client: OAuthClientInformationFull, authorization_code: str) -> AuthorizationCode | None:
        row = await run_in_threadpool(consume_code, authorization_code)  # consumed even if the exchange fails
        if row is None:
            return None
        d = row["data"]
        if d["client_id"] != client.client_id:
            return None
        return AuthorizationCode(
            code=authorization_code, scopes=[SCOPE], expires_at=row["expires_at"], client_id=d["client_id"],
            code_challenge=d["code_challenge"], redirect_uri=AnyUrl(d["redirect_uri"]),
            redirect_uri_provided_explicitly=d["redirect_explicit"], resource=d.get("resource"), subject=str(row["user_id"]))

    async def exchange_authorization_code(self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode) -> OAuthToken:
        return await run_in_threadpool(
            issue_tokens, uuid.UUID(authorization_code.subject or ""), client.client_id or "", SCOPE, authorization_code.resource)

    async def load_refresh_token(self, client: OAuthClientInformationFull, refresh_token: str) -> RefreshToken | None:
        row = await run_in_threadpool(lookup_refresh_token, refresh_token)
        if row is None or row["client_id"] != client.client_id:
            return None
        return RefreshToken(token=refresh_token, client_id=row["client_id"], scopes=[row["scope"]], expires_at=row["expires_at"],
                            resource=row["resource"], subject=str(row["user_id"]))

    async def exchange_refresh_token(self, client: OAuthClientInformationFull, refresh_token: RefreshToken, scopes: list[str]) -> OAuthToken:
        row = await run_in_threadpool(lookup_refresh_token, refresh_token.token)
        if row is None:
            raise TokenError("invalid_grant", "refresh token is no longer valid")
        return await run_in_threadpool(
            issue_tokens, row["user_id"], row["client_id"], row["scope"], row["resource"], row["family_id"], hash_token(refresh_token.token))

    async def load_access_token(self, token: str) -> AccessToken | None:
        row = await run_in_threadpool(lookup_access_token, token, False)
        if row is None:
            return None
        return AccessToken(token=token, client_id=row["client_id"], scopes=[row["scope"]], expires_at=row["expires_at"],
                           resource=row["resource"], subject=str(row["user_id"]))

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        await run_in_threadpool(revoke_by_token, token.token)


provider = TrialSightOAuthProvider()


# ---- Consent decisions (called by the JWT-authenticated JSON endpoints) -------------------

def consent_info(req_id: str) -> dict | None:
    pending = get_pending(req_id)
    if not pending:
        return None
    client = load_client(pending["client_id"])
    return {"client_name": (client.client_name if client and client.client_name else "An application"),
            "redirect_host": urlparse(pending["redirect_uri"]).netloc, "scope": SCOPE}


def decide(user_id: uuid.UUID, req_id: str, allow: bool) -> str | None:
    """Apply the user's decision; returns the URL to send the browser to, or None if the request expired or was already decided."""
    pending = take_pending(req_id)
    if not pending:
        return None
    redirect_uri = pending["redirect_uri"]  # validated against the client's registered URIs by the SDK
    if not allow:
        return construct_redirect_uri(redirect_uri, error="access_denied", state=pending.get("state"))
    code = create_code(user_id, pending)
    return construct_redirect_uri(redirect_uri, code=code, state=pending.get("state"))


# ---- App -----------------------------------------------------------------------------

def _authorize_endpoint(sdk_handler: AuthorizationHandler):
    async def endpoint(request: Request) -> Response:
        resource = request.query_params.get("resource") if request.method == "GET" else None
        origin = public_origin(request.headers, request.url.scheme)
        if resource is not None and not resource_matches(resource, origin):
            return JSONResponse({"error": "invalid_target", "error_description": f"resource must be {resource_url(origin)}"},
                                status_code=400, headers={"Cache-Control": "no-store"})
        return await sdk_handler.handle(request)

    return endpoint


def _revoke_endpoint():
    """RFC 7009 revocation. The SDK's handler requires a `client_secret` field even for public clients (its model has no
    default), so this endpoint is handled here."""
    authenticator = ClientAuthenticator(provider)

    async def endpoint(request: Request) -> Response:
        headers = {"Cache-Control": "no-store", "Pragma": "no-cache"}
        try:
            client = await authenticator.authenticate_request(request)
        except AuthenticationError as e:
            return JSONResponse({"error": "unauthorized_client", "error_description": e.message}, status_code=401, headers=headers)
        form = await request.form()
        token = form.get("token")
        if not isinstance(token, str) or not token:
            return JSONResponse({"error": "invalid_request", "error_description": "token is required"}, status_code=400, headers=headers)
        # Unknown tokens and other clients' tokens are ignored; the answer is 200 either way (RFC 7009).
        await run_in_threadpool(revoke_by_token, token, client.client_id)
        return Response(status_code=200, headers=headers)

    return cors_middleware(endpoint, ["POST", "OPTIONS"])


def build_app() -> Starlette:
    base = get_settings().public_base_url.rstrip("/") or "http://localhost"
    sdk_routes = create_auth_routes(
        provider,
        issuer_url=AnyHttpUrl(issuer_url(base)),
        client_registration_options=ClientRegistrationOptions(enabled=True, default_scopes=[SCOPE]),
        revocation_options=RevocationOptions(enabled=True),
    )
    routes: list[Route] = []
    for r in sdk_routes:
        if r.path == "/.well-known/oauth-authorization-server":
            continue  # served at the server root by app.main, with the right issuer
        if r.path == "/authorize":
            routes.append(Route("/authorize", endpoint=_authorize_endpoint(AuthorizationHandler(provider)), methods=["GET", "POST"]))
        elif r.path == "/register":
            routes.append(Route(r.path, endpoint=RateLimited(r.app, "oauth-register", "rl_oauth_register_per_hour", 3600), methods=list(r.methods or [])))
        elif r.path == "/revoke":
            routes.append(Route("/revoke", endpoint=_revoke_endpoint(), methods=["POST", "OPTIONS"]))
        elif r.path == "/token":
            routes.append(Route(r.path, endpoint=RateLimited(r.app, "oauth-token", "rl_oauth_token_per_minute", 60), methods=list(r.methods or [])))
        else:
            routes.append(r)
    return Starlette(routes=routes)
