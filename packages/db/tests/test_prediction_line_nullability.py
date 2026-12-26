"""Nullable prediction line and edge, and the downgrade that refuses to drop rows."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from db.migrate import downgrade, upgrade
from support import insert_game, insert_model, insert_player, insert_teams

TIP = datetime(2026, 3, 1, 0, 0, tzinfo=UTC)


def _error_text(exc: BaseException) -> str:
    parts: list[str] = []
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        parts.append(str(current))
        current = current.__cause__ or current.__context__
    return "\n".join(parts)


HEAD = "0006_player_game_stats_team_id"
PREVIOUS = "0004_bdl_opening_props"


def _nullability(url: str) -> dict[str, str]:
    import psycopg
    from psycopg.rows import dict_row

    with psycopg.connect(url, row_factory=dict_row) as conn:
        rows = conn.execute(
            """
            SELECT column_name, is_nullable
            FROM information_schema.columns
            WHERE table_schema = 'public'
              AND table_name = 'prediction_snapshots'
              AND column_name IN ('line', 'edge')
            """
        ).fetchall()
    return {row["column_name"]: row["is_nullable"] for row in rows}


def _revision(url: str) -> str:
    import psycopg

    with psycopg.connect(url) as conn:
        row = conn.execute("SELECT version_num FROM alembic_version").fetchone()
    assert row is not None
    return row[0]


def _seed(conn: object) -> None:
    insert_teams(conn)
    insert_player(conn, 10)
    insert_game(conn, 100, TIP)
    insert_model(conn, "pts-v1", "pts")


def _insert_prediction(conn: object, *, line: object, edge: object) -> None:
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO prediction_snapshots (
            game_id, player_id, market, snapshot_point, tip_utc,
            as_of, model_version, prediction, line, edge, gate_open, status
        ) VALUES (
            100, 10, 'pts', '12h', %(tip)s,
            %(tip)s, 'pts-v1', 20.0, %(line)s, %(edge)s, FALSE, 'active'
        )
        """,
        {"tip": TIP, "line": line, "edge": edge},
    )


def test_line_and_edge_are_nullable_together(empty_database: str) -> None:
    """A missing median stores NULL line and NULL edge, and one NULL is rejected."""
    import psycopg
    from psycopg.rows import dict_row

    upgrade(empty_database)
    assert _nullability(empty_database) == {"line": "YES", "edge": "YES"}
    with psycopg.connect(empty_database, row_factory=dict_row) as conn:
        _seed(conn)
        _insert_prediction(conn, line=None, edge=None)
        _insert_prediction_player(conn, player_id=11, line=Decimal("22.5"), edge=-1.5)
        stored = conn.execute(
            """
            SELECT player_id, line, edge
            FROM prediction_snapshots
            ORDER BY player_id
            """
        ).fetchall()
        assert stored[0]["line"] is None
        assert stored[0]["edge"] is None
        assert stored[1]["line"] == Decimal("22.5")
        assert stored[1]["edge"] == -1.5
        insert_player(conn, 14, first_name="Nan", last_name="Line")
        with pytest.raises(psycopg.errors.CheckViolation):
            with conn.transaction():
                _insert_prediction_player(conn, player_id=12, line=None, edge=1.0)
        with pytest.raises(psycopg.errors.CheckViolation):
            with conn.transaction():
                _insert_prediction_player(conn, player_id=13, line=22.5, edge=None)
        with pytest.raises(psycopg.errors.CheckViolation):
            with conn.transaction():
                conn.execute(
                    """
                    INSERT INTO prediction_snapshots (
                        game_id, player_id, market, snapshot_point, tip_utc,
                        as_of, model_version, prediction, line, edge, gate_open, status
                    ) VALUES (
                        100, 14, 'pts', '12h', %(tip)s,
                        %(tip)s, 'pts-v1', 20.0, 'NaN'::numeric, 0, FALSE, 'active'
                    )
                    """,
                    {"tip": TIP},
                )
        conn.rollback()


def _insert_prediction_player(conn: object, *, player_id: int, line: object, edge: object) -> None:
    insert_player(conn, player_id, first_name="P", last_name=str(player_id))
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO prediction_snapshots (
            game_id, player_id, market, snapshot_point, tip_utc,
            as_of, model_version, prediction, line, edge, gate_open, status
        ) VALUES (
            100, %(player_id)s, 'pts', '6h', %(tip)s,
            %(tip)s, 'pts-v1', 21.0, %(line)s, %(edge)s, FALSE, 'active'
        )
        """,
        {"player_id": player_id, "tip": TIP, "line": line, "edge": edge},
    )


def test_downgrade_refuses_null_rows_and_keeps_them(empty_database: str) -> None:
    """Downgrade fails while a NULL line exists and does not delete that row."""
    import psycopg
    from psycopg.rows import dict_row

    upgrade(empty_database)
    with psycopg.connect(empty_database, row_factory=dict_row) as conn:
        _seed(conn)
        _insert_prediction(conn, line=None, edge=None)
        conn.commit()
    with pytest.raises(Exception) as raised:
        downgrade(empty_database, PREVIOUS)
    assert "NULL rows exist" in _error_text(raised.value)
    assert _revision(empty_database) == HEAD
    with psycopg.connect(empty_database, row_factory=dict_row) as conn:
        rows = conn.execute("SELECT line, edge FROM prediction_snapshots").fetchall()
    assert len(rows) == 1
    assert rows[0]["line"] is None
    assert rows[0]["edge"] is None


def test_downgrade_restores_not_null_when_every_row_has_values(empty_database: str) -> None:
    """With no NULL line or edge, downgrade restores NOT NULL and upgrade returns."""
    upgrade(empty_database)
    downgrade(empty_database, PREVIOUS)
    assert _revision(empty_database) == PREVIOUS
    assert _nullability(empty_database) == {"line": "NO", "edge": "NO"}
    upgrade(empty_database)
    assert _revision(empty_database) == HEAD
    assert _nullability(empty_database) == {"line": "YES", "edge": "YES"}
