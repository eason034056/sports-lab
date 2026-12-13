"""Migration tests: empty database, downgrade, and a second upgrade."""

from __future__ import annotations

from db.migrate import downgrade, upgrade


def _application_tables(url: str) -> list[str]:
    import psycopg

    with psycopg.connect(url) as conn:
        rows = conn.execute(
            """
            SELECT tablename
            FROM pg_tables
            WHERE schemaname = 'public' AND tablename <> 'alembic_version'
            ORDER BY tablename
            """
        ).fetchall()
    return [row[0] for row in rows]


EXPECTED_TABLES = [
    "bdl_opening_props",
    "experiment_ledger",
    "games",
    "injury_report_rows",
    "injury_reports",
    "market_gate",
    "model_versions",
    "odds_median",
    "odds_raw",
    "player_game_stats",
    "players",
    "prediction_snapshots",
    "prop_line_observations",
    "snapshot_runs",
    "stats_quarantine",
    "teams",
]


def test_upgrade_downgrade_and_second_upgrade_are_idempotent(empty_database: str) -> None:
    """Migrations apply to an empty database, reverse, and apply again."""
    assert _application_tables(empty_database) == []

    upgrade(empty_database)
    assert _application_tables(empty_database) == EXPECTED_TABLES

    upgrade(empty_database)
    assert _application_tables(empty_database) == EXPECTED_TABLES

    downgrade(empty_database)
    assert _application_tables(empty_database) == []

    upgrade(empty_database)
    assert _application_tables(empty_database) == EXPECTED_TABLES
