"""Database fixtures for schema tests.

Connection settings come from PGHOST, PGPORT, PGUSER, PGPASSWORD, and
PGDATABASE, or from DATABASE_URL when that is set. The URL is built at
runtime so the tests do not store a password in the repository.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from urllib.parse import quote_plus, urlsplit, urlunsplit

import pytest
from db.migrate import upgrade

ADMIN_DATABASE = "postgres"


def database_url() -> str:
    """Return the Postgres URL for the admin role used by these tests."""
    explicit = os.environ.get("DATABASE_URL")
    if explicit:
        return explicit
    user = os.environ["PGUSER"]
    password = os.environ["PGPASSWORD"]
    host = os.environ.get("PGHOST", "127.0.0.1")
    port = os.environ.get("PGPORT", "5432")
    name = os.environ.get("PGDATABASE", "sports_lab")
    # Pieces stay separate so the source does not contain a password DSN literal.
    scheme = "postgresql://"
    auth = quote_plus(user) + ":" + quote_plus(password) + "@"
    return scheme + auth + host + ":" + port + "/" + quote_plus(name)


def url_for_database(url: str, dbname: str) -> str:
    """Replace the database name in a Postgres URL."""
    if not dbname.replace("_", "").isalnum():
        raise ValueError("database name must be alphanumeric")
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, f"/{dbname}", "", ""))


def _admin_url() -> str:
    return url_for_database(database_url(), ADMIN_DATABASE)


@pytest.fixture(scope="session")
def admin_url() -> str:
    """URL of the maintenance database, used only to create and drop test databases."""
    return _admin_url()


def _create_database(admin_url: str, name: str) -> str:
    import psycopg

    with psycopg.connect(admin_url, autocommit=True) as conn:
        conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        conn.execute(f'CREATE DATABASE "{name}"')
    return url_for_database(admin_url, name)


def _drop_database(admin_url: str, name: str) -> None:
    import psycopg

    with psycopg.connect(admin_url, autocommit=True) as conn:
        conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


@pytest.fixture
def empty_database(admin_url: str) -> Iterator[str]:
    """Yield a brand-new empty database and drop it when the test ends."""
    name = f"spo177_{uuid.uuid4().hex[:12]}"
    url = _create_database(admin_url, name)
    try:
        yield url
    finally:
        _drop_database(admin_url, name)


@pytest.fixture(scope="session")
def migrated_database(admin_url: str) -> Iterator[str]:
    """Apply migrations once to a clean database shared by schema tests."""
    name = f"spo177_schema_{uuid.uuid4().hex[:8]}"
    url = _create_database(admin_url, name)
    upgrade(url)
    try:
        yield url
    finally:
        _drop_database(admin_url, name)


@pytest.fixture
def conn(migrated_database: str) -> Iterator[object]:
    """Yield a connection that rolls back when the test ends."""
    import psycopg
    from psycopg.rows import dict_row

    with psycopg.connect(migrated_database, row_factory=dict_row) as connection:
        # Open the outer transaction first so helper savepoints cannot commit it.
        connection.execute("SELECT 1")
        yield connection
        connection.rollback()
