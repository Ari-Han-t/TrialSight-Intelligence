"""Claude integration endpoints used by the web app: API keys, connected apps (OAuth grants) and the consent decision.

These are normal JWT-authenticated JSON endpoints. The OAuth protocol endpoints themselves live in app.mcp_api.oauth (/oauth/*)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.api.deps import current_user, ip_rate_limit
from app.core.config import get_settings
from app.core.db import get_db
from app.core.errors import ConflictError, NotFoundError
from app.mcp_api import keys, oauth
from app.models.orm import ApiKey, User

router = APIRouter(tags=["claude"])
_consent_limit = ip_rate_limit("oauth-consent", "rl_oauth_token_per_minute", 60)


class ApiKeyIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class ApiKeyOut(BaseModel):
    id: uuid.UUID
    name: str
    prefix: str
    created_at: datetime
    last_used_at: datetime | None


class ApiKeyCreated(ApiKeyOut):
    key: str = Field(description="The full key. Shown once; only its hash is stored.")


def _key_out(k: ApiKey) -> ApiKeyOut:
    return ApiKeyOut(id=k.id, name=k.name, prefix=k.key_prefix, created_at=k.created_at, last_used_at=k.last_used_at)


@router.post("/api-keys", response_model=ApiKeyCreated, status_code=201, summary="Create an API key for the MCP endpoint (shown once)")
def create_api_key(body: ApiKeyIn, user: User = Depends(current_user), db: Session = Depends(get_db)) -> ApiKeyCreated:
    limit = get_settings().max_api_keys_per_user
    active = db.scalar(select(func.count()).select_from(ApiKey).where(ApiKey.user_id == user.id, ApiKey.revoked_at.is_(None))) or 0
    if active >= limit:
        raise ConflictError(f"You can have at most {limit} active API keys. Revoke one first.", code="too_many_keys")
    key = keys.generate_api_key()
    row = ApiKey(user_id=user.id, name=body.name.strip(), key_prefix=keys.key_display_prefix(key), key_hash=keys.hash_token(key))
    db.add(row)
    db.commit()
    db.refresh(row)
    return ApiKeyCreated(**_key_out(row).model_dump(), key=key)


@router.get("/api-keys", response_model=list[ApiKeyOut], summary="Active API keys (the key value is never returned again)")
def list_api_keys(user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[ApiKeyOut]:
    rows = db.scalars(select(ApiKey).where(ApiKey.user_id == user.id, ApiKey.revoked_at.is_(None)).order_by(ApiKey.created_at.desc()))
    return [_key_out(k) for k in rows]


@router.delete("/api-keys/{key_id}", status_code=204, summary="Revoke an API key")
def revoke_api_key(key_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)) -> Response:
    res = db.execute(update(ApiKey).where(ApiKey.id == key_id, ApiKey.user_id == user.id, ApiKey.revoked_at.is_(None)).values(revoked_at=func.now()))
    db.commit()
    if not res.rowcount:
        raise NotFoundError("API key not found")
    return Response(status_code=204)


class GrantOut(BaseModel):
    client_id: str
    client_name: str
    created_at: str | None
    last_used_at: str | None


@router.get("/connected-apps", response_model=list[GrantOut], summary="Apps (OAuth clients) the user has authorized")
def connected_apps(user: User = Depends(current_user)) -> list[dict]:
    return oauth.list_grants(user.id)


@router.delete("/connected-apps/{client_id}", status_code=204, summary="Disconnect an app: revokes all of its tokens")
def disconnect_app(client_id: str, user: User = Depends(current_user)) -> Response:
    if not oauth.revoke_grant(user.id, client_id):
        raise NotFoundError("App not found")
    return Response(status_code=204)


# ---- OAuth consent (called by the web app's /oauth/consent page) ----------------------

class ConsentInfo(BaseModel):
    client_name: str
    redirect_host: str
    scope: str
    scope_description: str
    email: str


class ConsentDecisionIn(BaseModel):
    req: str = Field(min_length=8, max_length=200)
    decision: Literal["allow", "deny"]


class ConsentDecisionOut(BaseModel):
    redirect_url: str


@router.get("/oauth/consent/info", response_model=ConsentInfo, dependencies=[Depends(_consent_limit)],
            summary="Details of a pending authorization request, for the consent page")
def consent_info(req: str, user: User = Depends(current_user)) -> ConsentInfo:
    info = oauth.consent_info(req)
    if info is None:
        raise NotFoundError("This authorization request has expired or was already used. Start again from the app.", code="request_expired")
    return ConsentInfo(**info, scope_description="Read your projects and documents, search evidence, and ask questions", email=user.email)


@router.post("/oauth/consent/decision", response_model=ConsentDecisionOut, dependencies=[Depends(_consent_limit)],
             summary="Approve or deny a pending authorization request; returns where to send the browser")
def consent_decision(body: ConsentDecisionIn, user: User = Depends(current_user)) -> ConsentDecisionOut:
    url = oauth.decide(user.id, body.req, body.decision == "allow")
    if url is None:
        raise NotFoundError("This authorization request has expired or was already used. Start again from the app.", code="request_expired")
    return ConsentDecisionOut(redirect_url=url)
