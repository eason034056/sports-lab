"""Downgrade of snapshot_runs statuses when claim rows already exist."""

from __future__ import annotations

from datetime import UTC, datetime

import psycopg
from db.migrate import downgrade, upgrade

TIP = datetime(2026, 1, 15, 17, 0, tzinfo=UTC)


def test_downgrade_maps_claim_statuses_before_restoring_the_check(empty_database: str) -> None:
    """claimed and running become failed, completed becomes done, then upgrade returns."""
    upgrade(empty_database)
    with psycopg.connect(empty_database) as conn:
        conn.execute(
            """
            INSERT INTO teams (team_id, abbreviation, full_name)
            VALUES (501, 'NSQ', 'North Squad'), (502, 'SSQ', 'South Squad')
            """
        )
        conn.execute(
            """
            INSERT INTO games (
                game_id, season, season_type, tip_utc, status,
                home_team_id, away_team_id, available_at
            ) VALUES (7001, '2025-26', 'regular', %s, 'Scheduled', 501, 502, %s)
            """,
            (TIP, TIP),
        )
        conn.execute(
            """
            INSERT INTO snapshot_runs (
                game_id, snapshot_point, tip_utc, target_at, status
            ) VALUES
                (7001, '12h', %s, %s, 'claimed'),
                (7001, '6h', %s, %s, 'running'),
                (7001, '3h', %s, %s, 'completed'),
                (7001, '1h', %s, %s, 'missed')
            """,
            (TIP, TIP, TIP, TIP, TIP, TIP, TIP, TIP),
        )
        conn.commit()

    downgrade(empty_database, "0001_core_schema")

    with psycopg.connect(empty_database) as conn:
        rows = conn.execute(
            """
            SELECT snapshot_point, status
            FROM snapshot_runs
            WHERE game_id = 7001
            ORDER BY snapshot_point
            """
        ).fetchall()
    assert rows == [("12h", "failed"), ("1h", "missed"), ("3h", "done"), ("6h", "failed")]

    upgrade(empty_database)
    with psycopg.connect(empty_database) as conn:
        version = conn.execute("SELECT version_num FROM alembic_version").fetchone()
        assert version is not None
        assert version[0] == "0006_player_game_stats_team_id"
        conn.execute(
            """
            INSERT INTO snapshot_runs (
                game_id, snapshot_point, tip_utc, target_at, status
            ) VALUES (7001, '12h', %s, %s, 'claimed')
            ON CONFLICT (game_id, snapshot_point, tip_utc) DO UPDATE SET status = 'claimed'
            """,
            (TIP, TIP),
        )
        conn.commit()
        stored = conn.execute(
            """
            SELECT status FROM snapshot_runs
            WHERE game_id = 7001 AND snapshot_point = '12h'
            """
        ).fetchone()
    assert stored == ("claimed",)
