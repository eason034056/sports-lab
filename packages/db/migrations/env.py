"""Alembic runtime. The database URL is supplied by ``db.migrate``."""

from __future__ import annotations

import logging

from alembic import context
from sqlalchemy import engine_from_config, pool

logging.getLogger("alembic").setLevel(logging.WARNING)

config = context.config


def run_migrations_offline() -> None:
    """Emit SQL without opening a connection."""
    url = config.get_main_option("sqlalchemy.url")
    context.configure(url=url, literal_binds=True, dialect_opts={"paramstyle": "named"})
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Apply revisions on a real connection and then close the pool."""
    section = config.get_section(config.config_ini_section, {})
    connectable = engine_from_config(section, prefix="sqlalchemy.", poolclass=pool.NullPool)
    try:
        with connectable.connect() as connection:
            context.configure(connection=connection, target_metadata=None)
            with context.begin_transaction():
                context.run_migrations()
    finally:
        connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
