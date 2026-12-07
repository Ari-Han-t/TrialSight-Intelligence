"""Test configuration.

Integration tests run against the real DATABASE_URL, but only when TRIALSIGHT_INTEGRATION=1, and only
inside a throwaway schema (`test_<random>`) selected through the connection's search_path. The schema
is dropped afterwards; the main schema is never touched."""

from __future__ import annotations

import hashlib
import os
import re
import uuid
from collections.abc import Iterator, Sequence

import pytest

INTEGRATION = os.environ.get("TRIALSIGHT_INTEGRATION") == "1"


class FakeEmbedder:
    """Deterministic bag-of-words hashing embedder (tests only; the real one is fastembed)."""

    dim = 384

    def _vec(self, text: str) -> list[float]:
        v = [0.0] * self.dim
        for tok in re.findall(r"[a-z0-9]+", text.lower()):
            h = int(hashlib.md5(tok.encode()).hexdigest(), 16)
            v[h % self.dim] += 1.0
        norm = sum(x * x for x in v) ** 0.5 or 1.0
        return [x / norm for x in v]

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._vec(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._vec(text)


@pytest.fixture(scope="session")
def test_schema() -> Iterator[str]:
    if not INTEGRATION:
        pytest.skip("set TRIALSIGHT_INTEGRATION=1 to run database integration tests")
    from alembic.config import Config
    from sqlalchemy import text

    from alembic import command
    from app.core.config import get_settings
    from app.core.db import direct_url, make_engine, session_factory, set_session_factory

    name = f"test_{uuid.uuid4().hex[:10]}"
    url = direct_url(get_settings().database_url)
    admin = make_engine(url)
    with admin.begin() as conn:
        conn.execute(text(f'CREATE SCHEMA "{name}"'))
    engine = make_engine(url, search_path=f'"{name}"')
    try:
        cfg = Config("alembic.ini")
        with engine.begin() as conn:
            cfg.attributes["connection"] = conn
            cfg.attributes["schema"] = name  # keep alembic_version inside the test schema
            command.upgrade(cfg, "head")
        set_session_factory(session_factory(engine))
        yield name
    finally:
        set_session_factory(None)
        engine.dispose()
        with admin.begin() as conn:
            conn.execute(text(f'DROP SCHEMA "{name}" CASCADE'))
        admin.dispose()


@pytest.fixture()
def db(test_schema):
    from app.core.db import new_session

    session = new_session()
    try:
        yield session
    finally:
        session.rollback()
        session.close()


@pytest.fixture(autouse=True)
def _fresh_limiter():
    from app.core.rate_limit import limiter

    limiter.reset()


@pytest.fixture(autouse=True)
def _scripted_agent_runs(monkeypatch):
    """The integration tests script the model's first step as a tool call, so the loop's pre-search must be off for them
    (tests/test_agent_loop.py covers the pre-search itself)."""
    from app.core.config import get_settings

    monkeypatch.setenv("AGENT_PREFETCH", "false")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture()
def client(test_schema, monkeypatch):
    from fastapi.testclient import TestClient

    from app.main import create_app
    from app.services import embeddings, ingestion

    embeddings.set_embedder(FakeEmbedder())
    ingestion.set_runner(ingestion.JobRunner(ingestion.InlineExecutor()))
    try:
        yield TestClient(create_app())
    finally:
        embeddings.set_embedder(None)
        ingestion.set_runner(None)
