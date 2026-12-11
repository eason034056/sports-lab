"""Ingest helper tests: zero minutes, null starter, and quarantine routing."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from db.ingest import PlayerGameStat, upsert_player_game_stat, upsert_player_game_stats

from .conftest import insert_game, insert_player, insert_teams

TIP = datetime(2026, 1, 15, 0, 0, tzinfo=UTC)


def _stat(
    conn: object,
    *,
    game_id: int,
    player_id: int,
    game_date: object,
    minutes: str = "0",
    starter: bool | None = None,
    pts: str | None = "10",
) -> PlayerGameStat:
    return PlayerGameStat(
        game_id=game_id,
        player_id=player_id,
        game_date_et=game_date,  # type: ignore[arg-type]
        starter=starter,
        minutes=Decimal(minutes),
        pts=None if pts is None else Decimal(pts),
        reb=Decimal("4"),
        ast=Decimal("3"),
        fg3m=Decimal("1"),
        stl=Decimal("0"),
        blk=Decimal("0"),
        available_at=TIP,
    )


def test_zero_minutes_and_null_starter_are_kept(conn: object) -> None:
    """A did-not-play row with min 0 and a null starter stays in player_game_stats."""
    insert_teams(conn)
    insert_player(conn, 10)
    game_date = insert_game(conn, 100, TIP)
    result = upsert_player_game_stat(
        conn,  # type: ignore[arg-type]
        _stat(conn, game_id=100, player_id=10, game_date=game_date, starter=None),
        source="bdl",
    )
    assert result.outcome == "inserted"

    row = conn.execute(  # type: ignore[attr-defined]
        """
        SELECT starter, "min"
        FROM player_game_stats
        WHERE game_id = 100 AND player_id = 10
        """
    ).fetchone()
    assert row["starter"] is None
    assert row["min"] == Decimal("0")
    assert row["min"] is not None


def test_same_player_and_date_with_a_different_game_is_quarantined(conn: object) -> None:
    """A second game_id for the same player and ET date is stored, not dropped."""
    insert_teams(conn)
    insert_player(conn, 10)
    insert_player(conn, 11, first_name="Jalen", last_name="Brunson", position="G")
    first_date = insert_game(conn, 100, TIP)
    second_date = insert_game(conn, 200, TIP)
    assert first_date == second_date

    kept = _stat(conn, game_id=100, player_id=10, game_date=first_date, minutes="0", pts="12")
    conflict = _stat(conn, game_id=200, player_id=10, game_date=second_date, minutes="0", pts="99")
    other = _stat(
        conn,
        game_id=200,
        player_id=11,
        game_date=second_date,
        minutes="32",
        starter=True,
        pts="28",
    )
    results = upsert_player_game_stats(conn, [kept, conflict, other], source="bdl")  # type: ignore[arg-type]
    assert [item.outcome for item in results] == ["inserted", "quarantined", "inserted"]

    stats = conn.execute(  # type: ignore[attr-defined]
        """
        SELECT game_id, player_id, starter, "min", pts
        FROM player_game_stats
        ORDER BY player_id, game_id
        """
    ).fetchall()
    assert [(row["game_id"], row["player_id"], row["min"], row["pts"]) for row in stats] == [
        (100, 10, Decimal("0"), Decimal("12")),
        (200, 11, Decimal("32"), Decimal("28")),
    ]
    assert stats[0]["starter"] is None
    assert stats[1]["starter"] is True

    quarantined = conn.execute(  # type: ignore[attr-defined]
        """
        SELECT player_id, game_date_et, game_id, conflict_reason, source, raw_payload
        FROM stats_quarantine
        """
    ).fetchall()
    assert len(quarantined) == 1
    row = quarantined[0]
    assert row["player_id"] == 10
    assert row["game_date_et"] == first_date
    assert row["game_id"] == 200
    assert row["conflict_reason"] == "player_date_game_id_collision"
    assert row["source"] == "bdl"
    assert row["raw_payload"]["game_id"] == 200
    assert row["raw_payload"]["min"] == "0"
    assert row["raw_payload"]["pts"] == "99"


def test_repeating_a_conflict_does_not_abort_or_duplicate(conn: object) -> None:
    """The same quarantined key can be written again without a second row or an exception."""
    insert_teams(conn)
    insert_player(conn, 10)
    game_date = insert_game(conn, 100, TIP)
    insert_game(conn, 200, TIP)
    first = _stat(conn, game_id=100, player_id=10, game_date=game_date)
    conflict = _stat(conn, game_id=200, player_id=10, game_date=game_date, pts="4")
    upsert_player_game_stat(conn, first, source="bdl")  # type: ignore[arg-type]
    again = upsert_player_game_stat(conn, conflict, source="bdl")  # type: ignore[arg-type]
    repeated = upsert_player_game_stat(conn, conflict, source="bdl")  # type: ignore[arg-type]
    assert again.outcome == "quarantined"
    assert repeated.outcome == "quarantined"
    count = conn.execute("SELECT count(*) AS n FROM stats_quarantine").fetchone()  # type: ignore[attr-defined]
    assert count["n"] == 1


def test_same_game_and_player_updates_in_place(conn: object) -> None:
    """A repeated primary key updates the stat row instead of quarantining it."""
    insert_teams(conn)
    insert_player(conn, 10)
    game_date = insert_game(conn, 100, TIP)
    original = _stat(conn, game_id=100, player_id=10, game_date=game_date, minutes="0", pts="1")
    updated = _stat(
        conn,
        game_id=100,
        player_id=10,
        game_date=game_date,
        minutes="36",
        starter=False,
        pts="30",
    )
    assert upsert_player_game_stat(conn, original, source="bdl").outcome == "inserted"  # type: ignore[arg-type]
    assert upsert_player_game_stat(conn, updated, source="bdl").outcome == "updated"  # type: ignore[arg-type]
    row = conn.execute(  # type: ignore[attr-defined]
        'SELECT starter, "min", pts FROM player_game_stats WHERE game_id = 100 AND player_id = 10'
    ).fetchone()
    assert row == {"starter": False, "min": Decimal("36"), "pts": Decimal("30")}
    assert conn.execute("SELECT count(*) AS n FROM stats_quarantine").fetchone()["n"] == 0  # type: ignore[attr-defined]


def test_negative_minutes_are_rejected_by_the_database(conn: object) -> None:
    """The helper does not hide a negative minute value inside quarantine."""
    import psycopg

    insert_teams(conn)
    insert_player(conn, 10)
    game_date = insert_game(conn, 100, TIP)
    bad = _stat(conn, game_id=100, player_id=10, game_date=game_date, minutes="-1")
    with pytest.raises(psycopg.errors.CheckViolation):
        upsert_player_game_stat(conn, bad, source="bdl")  # type: ignore[arg-type]
    assert conn.execute("SELECT count(*) AS n FROM player_game_stats").fetchone()["n"] == 0  # type: ignore[attr-defined]
    assert conn.execute("SELECT count(*) AS n FROM stats_quarantine").fetchone()["n"] == 0  # type: ignore[attr-defined]


def test_direct_insert_of_a_date_collision_is_rejected(conn: object) -> None:
    """Without the helper, the unique player/date key still rejects a second game."""
    import psycopg

    insert_teams(conn)
    insert_player(conn, 10)
    game_date = insert_game(conn, 100, TIP)
    insert_game(conn, 200, TIP)
    upsert_player_game_stat(
        conn,  # type: ignore[arg-type]
        _stat(conn, game_id=100, player_id=10, game_date=game_date),
        source="bdl",
    )
    with pytest.raises(psycopg.errors.UniqueViolation):
        with conn.transaction():  # type: ignore[attr-defined]
            conn.execute(  # type: ignore[attr-defined]
                """
                INSERT INTO player_game_stats (
                    game_id, player_id, game_date_et, starter, "min", available_at
                ) VALUES (200, 10, %s, NULL, 0, %s)
                """,
                (game_date, TIP),
            )
