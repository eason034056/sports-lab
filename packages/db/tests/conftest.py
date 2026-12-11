"""Database fixtures for schema tests.

Connection settings come from PGHOST, PGPORT, PGUSER, PGPASSWORD, and
PGDATABASE, or from DATABASE_URL when that is set. The URL is built at
runtime so the tests do not store a password in the repository.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from datetime import date, datetime
from urllib.parse import quote_plus, urlsplit, urlunsplit

import pytest
from db.migrate import downgrade, upgrade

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
    return (
        f"postgresql://{quote_plus(user)}:{quote_plus(password)}@{host}:{port}/{quote_plus(name)}"
    )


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
        yield connection
        connection.rollback()


def insert_teams(conn: object) -> None:
    """Insert the two teams most tests hang games and players on."""
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO teams (team_id, abbreviation, full_name, conference, division)
        VALUES
            (1, 'BOS', 'Boston Celtics', 'East', 'Atlantic'),
            (2, 'NYK', 'New York Knicks', 'East', 'Atlantic')
        """
    )


def insert_player(
    conn: object,
    player_id: int,
    *,
    team_id: int | None = 1,
    position: str | None = "F",
    first_name: str = "Jayson",
    last_name: str = "Tatum",
) -> None:
    """Insert one player. ``position`` and ``team_id`` may be null."""
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO players (player_id, first_name, last_name, full_name, position, team_id)
        VALUES (%s, %s, %s, %s, %s, %s)
        """,
        (player_id, first_name, last_name, f"{first_name} {last_name}", position, team_id),
    )


def insert_game(
    conn: object,
    game_id: int,
    tip: datetime,
    *,
    home_id: int = 1,
    away_id: int = 2,
    season: str = "2025-26",
    season_type: str = "regular",
    status: str | None = "Final",
) -> date:
    """Insert a game and return the ET date derived by the database."""
    row = conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO games (
            game_id, season, season_type, tip_utc, status,
            home_team_id, away_team_id, available_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        RETURNING game_date_et
        """,
        (game_id, season, season_type, tip, status, home_id, away_id, tip),
    ).fetchone()
    assert row is not None
    return row["game_date_et"]


def insert_model(conn: object, version: str, market: str = "pts") -> None:
    """Insert one candidate model version row."""
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO model_versions (
            version, market, family, trained_through, code_sha, feature_hash,
            metrics, s3_uri, status
        ) VALUES (
            %s, %s, 'baseline', DATE '2026-01-01', 'abc123', 'def456',
            '{"mae": 1.0}'::jsonb, 's3://models/example', 'candidate'
        )
        """,
        (version, market),
    )


# Re-export migration commands so migration tests can call them.
__all__ = [
    "admin_url",
    "conn",
    "downgrade",
    "empty_database",
    "insert_game",
    "insert_model",
    "insert_player",
    "insert_teams",
    "migrated_database",
    "upgrade",
]
