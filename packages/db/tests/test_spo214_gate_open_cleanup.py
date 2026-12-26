"""SPO-214: prediction_snapshots has no gate_open column.

``market_gate`` is the 40-cell source of truth. A prediction row does not
keep a historical copy of that decision.
"""

from __future__ import annotations

from datetime import UTC, datetime

from db.migrate import downgrade, upgrade
from support import insert_game, insert_model, insert_player, insert_teams

TIP = datetime(2026, 3, 5, 23, 0, tzinfo=UTC)
HEAD = "0007_drop_prediction_gate_open"
PREVIOUS = "0006_player_game_stats_team_id"


def _prediction_columns(conn: object) -> set[str]:
    rows = conn.execute(  # type: ignore[attr-defined]
        """
        SELECT column_name
        FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = 'prediction_snapshots'
        """
    ).fetchall()
    return {row["column_name"] for row in rows}


def test_prediction_snapshots_has_no_gate_open_column(conn: object) -> None:
    """The live table stores the prediction, line, and status without gate_open."""
    columns = _prediction_columns(conn)
    assert "gate_open" not in columns
    assert "prediction" in columns
    assert "status" in columns


def test_insert_prediction_without_gate_open(conn: object) -> None:
    """A snapshot insert lists the remaining columns and does not need gate_open."""
    insert_teams(conn)
    insert_player(conn, 10)
    insert_game(conn, 100, TIP)
    insert_model(conn, "pts-v1", "pts")
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO prediction_snapshots (
            game_id, player_id, market, snapshot_point, tip_utc,
            as_of, model_version, prediction, line, edge, status
        ) VALUES (
            100, 10, 'pts', '12h', %s,
            %s, 'pts-v1', 26.0, 25.5, 0.5, 'active'
        )
        """,
        (TIP, TIP),
    )
    row = conn.execute(  # type: ignore[attr-defined]
        """
        SELECT prediction, line, edge, status
        FROM prediction_snapshots
        WHERE game_id = 100 AND player_id = 10
        """
    ).fetchone()
    assert row["prediction"] == 26.0
    assert float(row["line"]) == 25.5
    assert row["edge"] == 0.5
    assert row["status"] == "active"
    assert "gate_open" not in row


def test_upgrade_downgrade_and_second_upgrade_restore_gate_open(empty_database: str) -> None:
    """Dropping gate_open is reversible. Existing prediction rows survive."""
    import psycopg
    from psycopg.rows import dict_row

    upgrade(empty_database)
    with psycopg.connect(empty_database, row_factory=dict_row) as conn:
        insert_teams(conn)
        insert_player(conn, 10)
        insert_game(conn, 100, TIP)
        insert_model(conn, "pts-v1", "pts")
        conn.execute(
            """
            INSERT INTO prediction_snapshots (
                game_id, player_id, market, snapshot_point, tip_utc,
                as_of, model_version, prediction, line, edge, status
            ) VALUES (
                100, 10, 'pts', '12h', %s,
                %s, 'pts-v1', 26.0, 25.5, 0.5, 'active'
            )
            """,
            (TIP, TIP),
        )
        conn.commit()
        revision = conn.execute("SELECT version_num FROM alembic_version").fetchone()
        assert revision["version_num"] == HEAD
        assert "gate_open" not in _prediction_columns(conn)

    downgrade(empty_database, PREVIOUS)
    with psycopg.connect(empty_database, row_factory=dict_row) as conn:
        columns = {
            row["column_name"]: (row["data_type"], row["is_nullable"], row["column_default"])
            for row in conn.execute(
                """
                SELECT column_name, data_type, is_nullable, column_default
                FROM information_schema.columns
                WHERE table_schema = 'public' AND table_name = 'prediction_snapshots'
                """
            ).fetchall()
        }
        assert columns["gate_open"][0] == "boolean"
        assert columns["gate_open"][1] == "NO"
        kept = conn.execute(
            """
            SELECT prediction, gate_open
            FROM prediction_snapshots
            WHERE game_id = 100 AND player_id = 10
            """
        ).fetchone()
        assert kept["prediction"] == 26.0
        assert kept["gate_open"] is False
        revision = conn.execute("SELECT version_num FROM alembic_version").fetchone()
        assert revision["version_num"] == PREVIOUS

    upgrade(empty_database)
    with psycopg.connect(empty_database, row_factory=dict_row) as conn:
        kept = conn.execute(
            """
            SELECT prediction, status
            FROM prediction_snapshots
            WHERE game_id = 100 AND player_id = 10
            """
        ).fetchone()
        assert kept["prediction"] == 26.0
        assert kept["status"] == "active"
        assert "gate_open" not in _prediction_columns(conn)
        revision = conn.execute("SELECT version_num FROM alembic_version").fetchone()
        assert revision["version_num"] == HEAD
