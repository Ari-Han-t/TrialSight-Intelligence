from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import current_user, ip_rate_limit
from app.core.config import get_settings
from app.core.db import get_db
from app.core.errors import AuthError, ConflictError
from app.core.security import create_access_token, hash_password, verify_password
from app.models.orm import User
from app.schemas.api import Credentials, MeResponse, StorageUsage, TokenResponse
from app.services import quota

router = APIRouter(prefix="/auth", tags=["auth"])
_auth_limit = ip_rate_limit("auth", "rl_auth_per_minute", 60)

# Verified against a throwaway hash so unknown emails cost the same time as wrong passwords.
_DUMMY_HASH = hash_password("not-a-real-password")


@router.post("/signup", response_model=TokenResponse, status_code=201, dependencies=[Depends(_auth_limit)])
def signup(body: Credentials, db: Session = Depends(get_db)) -> TokenResponse:
    email = body.email.lower()
    user = User(email=email, password_hash=hash_password(body.password))
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise ConflictError("An account with this email already exists", code="email_taken") from None
    return TokenResponse(access_token=create_access_token(user.id))


@router.post("/login", response_model=TokenResponse, dependencies=[Depends(_auth_limit)])
def login(body: Credentials, db: Session = Depends(get_db)) -> TokenResponse:
    user = db.scalar(select(User).where(User.email == body.email.lower()))
    ok = verify_password(body.password, user.password_hash if user else _DUMMY_HASH)
    if not user or not ok:
        raise AuthError("Incorrect email or password")
    return TokenResponse(access_token=create_access_token(user.id))


@router.get("/me", response_model=MeResponse)
def me(user=Depends(current_user), db: Session = Depends(get_db)) -> MeResponse:
    s = get_settings()
    return MeResponse(
        id=user.id, email=user.email, created_at=user.created_at,
        storage=StorageUsage(used_bytes=quota.used_bytes(db, user.id), quota_bytes=s.user_quota_bytes, max_file_bytes=s.max_file_bytes),
    )
