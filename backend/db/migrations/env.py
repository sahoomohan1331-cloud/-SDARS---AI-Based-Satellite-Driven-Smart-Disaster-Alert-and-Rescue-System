"""Alembic migration environment for ORION."""
from __future__ import annotations

import os
import sys
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from dotenv import load_dotenv
from sqlalchemy import create_engine, pool

BACKEND_DIR = Path(__file__).resolve().parents[2]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

load_dotenv(BACKEND_DIR / ".env", override=False)

# Prevent db.database import from triggering a nested init_db()/alembic upgrade.
sys._orion_in_alembic = True  # type: ignore[attr-defined]
try:
    from db.database import Base, DB_URL, normalize_database_url  # noqa: E402
finally:
    sys._orion_in_alembic = False  # type: ignore[attr-defined]

config = context.config

if config.config_file_name is not None and not config.attributes.get("skip_logging_config"):
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata


def _resolve_url() -> str:
    attr_url = config.attributes.get("database_url")
    if attr_url:
        return normalize_database_url(str(attr_url))
    env_url = os.getenv("DATABASE_URL", "").strip()
    unpooled_url = os.getenv("DATABASE_URL_UNPOOLED", "").strip()
    # Direct connection required for Alembic DDL when Neon PgBouncer is pooled.
    if unpooled_url and not env_url.lower().startswith("sqlite"):
        return normalize_database_url(unpooled_url)
    if env_url:
        return normalize_database_url(env_url)
    return normalize_database_url(DB_URL)


def run_migrations_offline() -> None:
    url = _resolve_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=url.lower().startswith("sqlite"),
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    provided_connection = config.attributes.get("connection")
    if provided_connection is not None:
        is_sqlite = provided_connection.dialect.name == "sqlite"
        context.configure(
            connection=provided_connection,
            target_metadata=target_metadata,
            render_as_batch=is_sqlite,
        )
        with context.begin_transaction():
            context.run_migrations()
        return

    url = _resolve_url()
    is_sqlite = url.lower().startswith("sqlite")
    kwargs = {"poolclass": pool.NullPool}
    if is_sqlite:
        kwargs["connect_args"] = {"check_same_thread": False}
    connectable = create_engine(url, **kwargs)
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            render_as_batch=is_sqlite,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
