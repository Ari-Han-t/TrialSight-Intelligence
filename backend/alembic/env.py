"""Alembic environment. Uses the direct (non-pooled) Neon host: migrations need session state.

Tests set `config.attributes["connection"]` to run migrations inside a throwaway schema."""

from alembic import context
from app.core.config import get_settings
from app.core.db import direct_url, make_engine
from app.models.orm import Base

config = context.config
target_metadata = Base.metadata


def run_migrations_online() -> None:
    connection = config.attributes.get("connection")
    if connection is not None:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            version_table_schema=config.attributes.get("schema"),
        )
        with context.begin_transaction():
            context.run_migrations()
        return
    engine = make_engine(direct_url(get_settings().database_url))
    with engine.connect() as conn:
        context.configure(connection=conn, target_metadata=target_metadata, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    raise RuntimeError("offline migrations are not supported (pgvector DDL needs a live database)")
run_migrations_online()
