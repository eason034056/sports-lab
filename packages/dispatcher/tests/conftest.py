"""Postgres fixture for dispatcher tests.

The daily job commits, so each test gets its own database.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from urllib.parse import quote_plus, urlsplit, urlunsplit

import psycopg
import pytest
from db.migrate import upgrade
from priced_slate import seed_priced_slate
from psycopg.rows import dict_row


def _database_url() -> str:
    explicit = os.environ.get("DATABASE_URL")
    if explicit:
        return explicit
    user = os.environ["PGUSER"]
    password = os.environ["PGPASSWORD"]
    host = os.environ.get("PGHOST", "127.0.0.1")
    port = os.environ.get("PGPORT", "5432")
    name = os.environ.get("PGDATABASE", "sports_lab")
    scheme = "postgresql://"
    auth = quote_plus(user) + ":" + quote_plus(password) + "@"
    return scheme + auth + host + ":" + port + "/" + quote_plus(name)


def _url_for_database(url: str, dbname: str) -> str:
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, f"/{dbname}", "", ""))


@pytest.fixture
def conn() -> Iterator[object]:
    """Apply migrations to a throwaway database and roll the test back."""
    admin = _url_for_database(_database_url(), "postgres")
    name = f"spo183_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(admin, autocommit=True) as connection:
        connection.execute(f'CREATE DATABASE "{name}"')
    url = _url_for_database(admin, name)
    upgrade(url)
    with psycopg.connect(url, row_factory=dict_row) as connection:
        connection.execute("SELECT 1")
        yield connection
        connection.rollback()
    with psycopg.connect(admin, autocommit=True) as connection:
        connection.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


@pytest.fixture
def slate(conn: object) -> object:
    """Three seasons of lines and prices for one player."""
    seed_priced_slate(conn)
    return conn
