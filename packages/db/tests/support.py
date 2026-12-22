"""Row builders shared by the live database tests."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any


def insert_teams(conn: Any) -> None:
    """Insert the two teams most tests hang games and players on."""
    conn.execute(
        """
        INSERT INTO teams (team_id, abbreviation, full_name, conference, division)
        VALUES
            (1, 'BOS', 'Boston Celtics', 'East', 'Atlantic'),
            (2, 'NYK', 'New York Knicks', 'East', 'Atlantic')
        """
    )


def insert_player(
    conn: Any,
    player_id: int,
    *,
    team_id: int | None = 1,
    position: str | None = "F",
    first_name: str = "Jayson",
    last_name: str = "Tatum",
) -> None:
    """Insert one player. ``position`` and ``team_id`` may be null."""
    conn.execute(
        """
        INSERT INTO players (player_id, first_name, last_name, full_name, position, team_id)
        VALUES (%s, %s, %s, %s, %s, %s)
        """,
        (player_id, first_name, last_name, f"{first_name} {last_name}", position, team_id),
    )


def insert_game(
    conn: Any,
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
    row = conn.execute(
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


def insert_model(conn: Any, version: str, market: str = "pts") -> None:
    """Insert one candidate model version row."""
    conn.execute(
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
