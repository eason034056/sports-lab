"""SPO-213: player_game_stats.team_id is a nullable club for that game."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from db.ingest import PlayerGameStat, upsert_player_game_stat
from db.migrate import downgrade, upgrade
from support import insert_game, insert_player, insert_teams

TIP = datetime(2026, 3, 5, 23, 0, tzinfo=UTC)
HEAD = "0007_drop_prediction_gate_open"
PREVIOUS = "0005_prediction_line_nullable"


def _stat(
    *, game_id: int, player_id: int, game_date: object, team_id: int | None
) -> PlayerGameStat:
    return PlayerGameStat(
        game_id=game_id,
        player_id=player_id,
        game_date_et=game_date,  # type: ignore[arg-type]
        starter=True,
        minutes=Decimal("30"),
        pts=Decimal("18"),
        reb=Decimal("4"),
        ast=Decimal("3"),
        fg3m=Decimal("1"),
        stl=Decimal("0"),
        blk=Decimal("0"),
        available_at=TIP,
        team_id=team_id,
    )


def test_player_game_stats_has_nullable_team_id_fk_and_index(conn: object) -> None:
    """The live table gains a nullable team_id that references teams.team_id."""
    column = conn.execute(  # type: ignore[attr-defined]
        """
        SELECT data_type, is_nullable
        FROM information_schema.columns
        WHERE table_schema = 'public'
          AND table_name = 'player_game_stats'
          AND column_name = 'team_id'
        """
    ).fetchone()
    assert column == {"data_type": "bigint", "is_nullable": "YES"}

    fk = conn.execute(  # type: ignore[attr-defined]
        """
        SELECT tc.constraint_name, kcu.column_name, ccu.table_name AS foreign_table,
               ccu.column_name AS foreign_column
        FROM information_schema.table_constraints AS tc
        JOIN information_schema.key_column_usage AS kcu
          ON tc.constraint_name = kcu.constraint_name
         AND tc.table_schema = kcu.table_schema
        JOIN information_schema.constraint_column_usage AS ccu
          ON ccu.constraint_name = tc.constraint_name
         AND ccu.table_schema = tc.table_schema
        WHERE tc.table_schema = 'public'
          AND tc.table_name = 'player_game_stats'
          AND tc.constraint_type = 'FOREIGN KEY'
          AND kcu.column_name = 'team_id'
        """
    ).fetchone()
    assert fk is not None
    assert fk["foreign_table"] == "teams"
    assert fk["foreign_column"] == "team_id"
    assert fk["constraint_name"] == "player_game_stats_team_id_fkey"

    index = conn.execute(  # type: ignore[attr-defined]
        """
        SELECT indexname
        FROM pg_indexes
        WHERE schemaname = 'public'
          AND tablename = 'player_game_stats'
          AND indexname = 'player_game_stats_team_id_idx'
        """
    ).fetchone()
    assert index is not None


def test_existing_insert_without_team_id_still_stores_a_null(conn: object) -> None:
    """Older INSERT lists stay valid. The new column defaults to NULL."""
    insert_teams(conn)
    insert_player(conn, 10)
    game_date = insert_game(conn, 100, TIP)
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO player_game_stats (
            game_id, player_id, game_date_et, starter, "min",
            pts, reb, ast, fg3m, stl, blk, available_at
        ) VALUES (
            100, 10, %s, TRUE, 30, 18, 4, 3, 1, 0, 0, %s
        )
        """,
        (game_date, TIP),
    )
    row = conn.execute(  # type: ignore[attr-defined]
        "SELECT team_id FROM player_game_stats WHERE game_id = 100 AND player_id = 10"
    ).fetchone()
    assert row["team_id"] is None


def test_upsert_writes_team_id_and_reingest_fills_a_null(conn: object) -> None:
    """A box-score write stores the club for that game. A later write fills NULL."""
    insert_teams(conn)
    insert_player(conn, 10)
    game_date = insert_game(conn, 100, TIP)
    first = upsert_player_game_stat(
        conn,  # type: ignore[arg-type]
        _stat(game_id=100, player_id=10, game_date=game_date, team_id=1),
        source="bdl",
    )
    assert first.outcome == "inserted"
    stored = conn.execute(  # type: ignore[attr-defined]
        "SELECT team_id FROM player_game_stats WHERE game_id = 100 AND player_id = 10"
    ).fetchone()
    assert stored["team_id"] == 1

    conn.execute(  # type: ignore[attr-defined]
        "UPDATE player_game_stats SET team_id = NULL WHERE game_id = 100 AND player_id = 10"
    )
    second = upsert_player_game_stat(
        conn,  # type: ignore[arg-type]
        _stat(game_id=100, player_id=10, game_date=game_date, team_id=1),
        source="bdl",
    )
    assert second.outcome == "updated"
    filled = conn.execute(  # type: ignore[attr-defined]
        "SELECT team_id FROM player_game_stats WHERE game_id = 100 AND player_id = 10"
    ).fetchone()
    assert filled["team_id"] == 1


def test_upsert_without_team_id_does_not_clear_a_stored_club(conn: object) -> None:
    """A rewrite that omits team_id keeps the club already stored for that game."""
    insert_teams(conn)
    insert_player(conn, 10)
    game_date = insert_game(conn, 100, TIP)
    upsert_player_game_stat(
        conn,  # type: ignore[arg-type]
        _stat(game_id=100, player_id=10, game_date=game_date, team_id=1),
        source="bdl",
    )
    upsert_player_game_stat(
        conn,  # type: ignore[arg-type]
        _stat(game_id=100, player_id=10, game_date=game_date, team_id=None),
        source="bdl",
    )
    stored = conn.execute(  # type: ignore[attr-defined]
        "SELECT team_id FROM player_game_stats WHERE game_id = 100 AND player_id = 10"
    ).fetchone()
    assert stored["team_id"] == 1


def test_upgrade_downgrade_and_second_upgrade_keep_existing_rows(empty_database: str) -> None:
    """Adding team_id is reversible. Existing box scores survive the round trip."""
    import psycopg
    from psycopg.rows import dict_row

    upgrade(empty_database)
    with psycopg.connect(empty_database, row_factory=dict_row) as conn:
        insert_teams(conn)
        insert_player(conn, 10)
        game_date = insert_game(conn, 100, TIP)
        conn.execute(
            """
            INSERT INTO player_game_stats (
                game_id, player_id, game_date_et, starter, "min",
                pts, reb, ast, fg3m, stl, blk, available_at, team_id
            ) VALUES (
                100, 10, %s, TRUE, 30, 18, 4, 3, 1, 0, 0, %s, 1
            )
            """,
            (game_date, TIP),
        )
        conn.commit()

    downgrade(empty_database, PREVIOUS)
    with psycopg.connect(empty_database, row_factory=dict_row) as conn:
        columns = {
            row["column_name"]
            for row in conn.execute(
                """
                SELECT column_name
                FROM information_schema.columns
                WHERE table_schema = 'public' AND table_name = 'player_game_stats'
                """
            ).fetchall()
        }
        assert "team_id" not in columns
        kept = conn.execute(
            "SELECT pts FROM player_game_stats WHERE game_id = 100 AND player_id = 10"
        ).fetchone()
        assert kept["pts"] == 18
        revision = conn.execute("SELECT version_num FROM alembic_version").fetchone()
        assert revision["version_num"] == PREVIOUS

    upgrade(empty_database)
    with psycopg.connect(empty_database, row_factory=dict_row) as conn:
        row = conn.execute(
            """
            SELECT pts, team_id
            FROM player_game_stats
            WHERE game_id = 100 AND player_id = 10
            """
        ).fetchone()
        assert row["pts"] == 18
        assert row["team_id"] is None
        revision = conn.execute("SELECT version_num FROM alembic_version").fetchone()
        assert revision["version_num"] == HEAD


def test_team_id_must_reference_a_stored_club(conn: object) -> None:
    """A team_id that is not in teams is rejected."""
    import psycopg

    insert_teams(conn)
    insert_player(conn, 10)
    game_date = insert_game(conn, 100, TIP)
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        with conn.transaction():  # type: ignore[attr-defined]
            conn.execute(  # type: ignore[attr-defined]
                """
                INSERT INTO player_game_stats (
                    game_id, player_id, game_date_et, starter, "min",
                    pts, reb, ast, fg3m, stl, blk, available_at, team_id
                ) VALUES (
                    100, 10, %s, TRUE, 30, 18, 4, 3, 1, 0, 0, %s, 99
                )
                """,
                (game_date, TIP),
            )
