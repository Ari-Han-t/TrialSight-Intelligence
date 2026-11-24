from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.llm.router import get_router
from app.schemas.api import HealthOut

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthOut)
def health(db: Session = Depends(get_db)) -> HealthOut:
    try:
        db.execute(text("select 1"))
        ok = True
    except Exception:
        ok = False
    return HealthOut(status="ok", database=ok)


@router.get("/health/llm", summary="LLM provider status and usage counters (no secrets, no prompts)")
def health_llm() -> dict:
    return get_router().health()
