from __future__ import annotations

import uuid
from collections.abc import Callable

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import get_db
from app.core.errors import AuthError, NotFoundError
from app.core.rate_limit import limiter
from app.core.security import decode_access_token
from app.models.orm import Document, IngestionJob, Project, User

bearer = HTTPBearer(auto_error=False, description="JWT from POST /auth/login")


def current_user(
    creds: HTTPAuthorizationCredentials | None = Depends(bearer), db: Session = Depends(get_db)
) -> User:
    if creds is None:
        raise AuthError("Not authenticated")
    user = db.get(User, decode_access_token(creds.credentials))
    if user is None:
        raise AuthError("User no longer exists")
    return user


def owned_project(db: Session, user: User, project_id: uuid.UUID) -> Project:
    project = db.get(Project, project_id)
    if project is None or project.user_id != user.id:
        raise NotFoundError("Project not found")  # 404, never 403: do not reveal other users' ids
    return project


def owned_document(db: Session, user: User, document_id: uuid.UUID) -> Document:
    doc = db.get(Document, document_id)
    if doc is None or doc.user_id != user.id:
        raise NotFoundError("Document not found")
    return doc


def owned_job(db: Session, user: User, job_id: uuid.UUID) -> IngestionJob:
    job = db.get(IngestionJob, job_id)
    if job is None or job.user_id != user.id:
        raise NotFoundError("Job not found")
    return job


def user_rate_limit(bucket: str, setting: str, window_seconds: int) -> Callable[..., None]:
    """Dependency factory: limit per authenticated user. The limit is read from settings per call."""

    def dep(user: User = Depends(current_user)) -> None:
        limiter.check(bucket, str(user.id), getattr(get_settings(), setting), window_seconds)

    return dep


def ip_rate_limit(bucket: str, setting: str, window_seconds: int) -> Callable[..., None]:
    def dep(request: Request) -> None:
        ip = request.client.host if request.client else "unknown"
        limiter.check(bucket, ip, getattr(get_settings(), setting), window_seconds)

    return dep
