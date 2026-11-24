"""Upload limits. Original PDFs live in Postgres (bytea), so we cap file size and per-user bytes.

Neon's free tier holds 0.5 GB in total. The quota counts original PDF bytes only; chunks,
embeddings (384 float4 = 1.5 KB each), thumbnails and indexes add roughly as much again, so with
the 200 MB default quota two or three fully-loaded users already fill a free database. Tune
USER_QUOTA_BYTES to the number of users you expect."""

from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import QuotaExceededError
from app.models.orm import Document


def used_bytes(db: Session, user_id: uuid.UUID) -> int:
    return int(db.scalar(select(func.coalesce(func.sum(Document.byte_size), 0)).where(Document.user_id == user_id)) or 0)


def check_upload_allowed(size: int, used: int, *, max_file: int, quota: int) -> None:
    """Pure check (unit-tested): raise QuotaExceededError if this file may not be stored."""
    if size <= 0:
        raise QuotaExceededError("File is empty", code="empty_file", status_code=400)
    if size > max_file:
        raise QuotaExceededError(
            f"File is {size / 1e6:.1f} MB; the per-file limit is {max_file / 1e6:.0f} MB", code="file_too_large"
        )
    if used + size > quota:
        raise QuotaExceededError(
            f"Storage quota exceeded: {used / 1e6:.0f} MB used of {quota / 1e6:.0f} MB; delete documents to free space",
            code="quota_exceeded",
        )


def enforce(db: Session, user_id: uuid.UUID, size: int) -> None:
    s = get_settings()
    check_upload_allowed(size, used_bytes(db, user_id), max_file=s.max_file_bytes, quota=s.user_quota_bytes)
