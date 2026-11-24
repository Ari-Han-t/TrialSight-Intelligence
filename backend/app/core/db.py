"""SQLAlchemy engine / session setup for Postgres (psycopg v3)."""

from __future__ import annotations

from collections.abc import Iterator
from functools import lru_cache

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings


def to_sqlalchemy_url(url: str) -> str:
    """Convert a libpq-style URL to the SQLAlchemy psycopg3 dialect, keeping query params
    (sslmode, channel_binding) untouched."""
    for prefix in ("postgresql://", "postgres://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


def direct_url(url: str) -> str:
    """Neon's pooled host ('-pooler') runs PgBouncer in transaction mode, which does not support
    session state (search_path, advisory locks). Migrations and tests use the direct host."""
    return url.replace("-pooler.", ".", 1)


def make_engine(url: str | None = None, *, search_path: str | None = None) -> Engine:
    s = get_settings()
    connect_args: dict[str, object] = {
        # PgBouncer (transaction mode) cannot reuse server-side prepared statements.
        "prepare_threshold": None,
    }
    if search_path:
        connect_args["options"] = f"-csearch_path={search_path},public"
    return create_engine(
        to_sqlalchemy_url(url or s.database_url),
        pool_size=s.db_pool_size,
        max_overflow=s.db_max_overflow,
        pool_pre_ping=True,
        pool_recycle=300,
        connect_args=connect_args,
    )


@lru_cache
def get_engine() -> Engine:
    return make_engine()


def session_factory(engine: Engine | None = None) -> sessionmaker[Session]:
    return sessionmaker(bind=engine or get_engine(), autoflush=False, expire_on_commit=False)


_factory_override: sessionmaker[Session] | None = None


def set_session_factory(factory: sessionmaker[Session] | None) -> None:
    """Used by tests to point the whole app (including background workers) at a test schema."""
    global _factory_override
    _factory_override = factory


def new_session() -> Session:
    return (_factory_override or session_factory())()


def get_db() -> Iterator[Session]:
    db = new_session()
    try:
        yield db
    finally:
        db.close()
