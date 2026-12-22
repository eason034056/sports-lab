"""Adversarial probes for the core schema, ingest helper, and median math.

``test_core_tables_carry_a_league_key`` stays expected-fail. Sports Lab v2 is
NBA-only, so these tables do not carry a league column.
"""

from __future__ import annotations

import threading
import time
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from urllib.parse import quote_plus, urlsplit, urlunsplit

import psycopg
import pytest
from alembic.config import Config
from db.ingest import PlayerGameStat, upsert_player_game_stat
from db.median import (
    VendorQuote,
    american_implied_probability,
    main_ou_median,
    select_main_quote,
)
from db.migrate import downgrade, to_sqlalchemy_url, upgrade
from psycopg.rows import dict_row
from support import insert_game, insert_model, insert_player, insert_teams

REPO_ROOT = Path(__file__).resolve().parents[3]
TIP = datetime(2026, 1, 15, 0, 0, tzinfo=UTC)
AVAILABLE = datetime(2026, 1, 14, 12, 0, tzinfo=UTC)


def _stat(
    game_id: int,
    player_id: int,
    game_date: date,
    *,
    minutes: str = "0",
    starter: bool | None = None,
    pts: str | None = "10",
) -> PlayerGameStat:
    """Build one box-score row. ``minutes`` is a decimal string, and zero is allowed."""
    return PlayerGameStat(
        game_id=game_id,
        player_id=player_id,
        game_date_et=game_date,
        starter=starter,
        minutes=Decimal(minutes),
        pts=None if pts is None else Decimal(pts),
        reb=Decimal("1"),
        ast=Decimal("1"),
        fg3m=Decimal("0"),
        stl=Decimal("0"),
        blk=Decimal("0"),
        available_at=AVAILABLE,
    )


def _quote(
    vendor: str,
    line: str,
    over: int | None,
    under: int | None,
    *,
    overlap: bool = True,
) -> VendorQuote:
    """One ladder rung. Prices are American odds; ``line`` is the points total."""
    return VendorQuote(vendor, Decimal(line), over, under, overlap)


def _local_et(conn: object, game_id: int) -> tuple[str, str]:
    """Return ``(game_date_et, America/New_York wall time)`` for one game."""
    row = conn.execute(  # type: ignore[attr-defined]
        """
        SELECT game_date_et::text AS game_date,
               to_char(
                   tip_utc AT TIME ZONE 'America/New_York',
                   'YYYY-MM-DD HH24:MI:SS'
               ) AS local_time
        FROM games
        WHERE game_id = %s
        """,
        (game_id,),
    ).fetchone()
    return row["game_date"], row["local_time"]


def test_game_date_et_is_a_generated_column_not_a_trigger(conn: object) -> None:
    """``game_date_et`` is stored by ``game_date_et_from_tip``. Games have no trigger."""
    column = conn.execute(  # type: ignore[attr-defined]
        """
        SELECT is_generated, generation_expression
        FROM information_schema.columns
        WHERE table_schema = 'public'
          AND table_name = 'games'
          AND column_name = 'game_date_et'
        """
    ).fetchone()
    assert column["is_generated"] == "ALWAYS"
    assert "game_date_et_from_tip" in column["generation_expression"]
    triggers = conn.execute(  # type: ignore[attr-defined]
        """
        SELECT t.tgname
        FROM pg_trigger AS t
        JOIN pg_class AS c ON c.oid = t.tgrelid
        JOIN pg_namespace AS n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public'
          AND c.relname = 'games'
          AND NOT t.tgisinternal
        """
    ).fetchall()
    assert triggers == []
    function = conn.execute(  # type: ignore[attr-defined]
        """
        SELECT p.provolatile, p.proconfig
        FROM pg_proc AS p
        JOIN pg_namespace AS n ON n.oid = p.pronamespace
        WHERE n.nspname = 'public' AND p.proname = 'game_date_et_from_tip'
        """
    ).fetchone()
    assert function["provolatile"] == "i"
    assert function["proconfig"] == ["search_path=pg_catalog"]


def test_et_date_boundaries_include_dst_gaps_and_ignore_session_timezone(conn: object) -> None:
    """Midnight, the spring-forward gap, and both fall-back instants stay on the ET date."""
    insert_teams(conn)
    cases = [
        (1, datetime(2026, 1, 15, 0, 0, tzinfo=UTC), "2026-01-14", "2026-01-14 19:00:00"),
        (2, datetime(2026, 1, 15, 4, 59, 59, tzinfo=UTC), "2026-01-14", "2026-01-14 23:59:59"),
        (3, datetime(2026, 1, 15, 5, 0, 0, tzinfo=UTC), "2026-01-15", "2026-01-15 00:00:00"),
        (4, datetime(2026, 3, 8, 6, 59, 59, tzinfo=UTC), "2026-03-08", "2026-03-08 01:59:59"),
        (5, datetime(2026, 3, 8, 7, 0, 0, tzinfo=UTC), "2026-03-08", "2026-03-08 03:00:00"),
        (6, datetime(2026, 11, 1, 5, 30, tzinfo=UTC), "2026-11-01", "2026-11-01 01:30:00"),
        (7, datetime(2026, 11, 1, 6, 30, tzinfo=UTC), "2026-11-01", "2026-11-01 01:30:00"),
        (8, datetime(2026, 11, 1, 3, 59, 59, tzinfo=UTC), "2026-10-31", "2026-10-31 23:59:59"),
        (9, datetime(2026, 11, 1, 4, 0, 0, tzinfo=UTC), "2026-11-01", "2026-11-01 00:00:00"),
    ]
    for game_id, tip, expected_date, expected_local in cases:
        insert_game(conn, game_id, tip)
        game_date, local_time = _local_et(conn, game_id)
        assert (game_date, local_time) == (expected_date, expected_local)

    conn.execute("SET LOCAL TIME ZONE 'Pacific/Kiritimati'")  # type: ignore[attr-defined]
    insert_game(conn, 10, datetime(2026, 1, 15, 5, 0, tzinfo=UTC))
    game_date, local_time = _local_et(conn, 10)
    assert (game_date, local_time) == ("2026-01-15", "2026-01-15 00:00:00")


def test_same_et_date_tip_change_keeps_stats_attached(conn: object) -> None:
    """Moving tip inside the same ET date rewrites nothing the stat foreign key points at."""
    insert_teams(conn)
    insert_player(conn, 10)
    early = datetime(2026, 1, 20, 0, 0, tzinfo=UTC)
    later = datetime(2026, 1, 20, 3, 0, tzinfo=UTC)
    game_date = insert_game(conn, 100, early)
    upsert_player_game_stat(conn, _stat(100, 10, game_date, minutes="12"), source="bdl")  # type: ignore[arg-type]
    updated = conn.execute(  # type: ignore[attr-defined]
        """
        UPDATE games
        SET tip_utc = %s
        WHERE game_id = 100
        RETURNING game_date_et
        """,
        (later,),
    ).fetchone()
    stat = conn.execute(  # type: ignore[attr-defined]
        'SELECT game_date_et, "min" FROM player_game_stats WHERE game_id = 100'
    ).fetchone()
    assert updated["game_date_et"] == game_date
    assert stat["game_date_et"] == game_date
    assert stat["min"] == Decimal("12")
    with pytest.raises(psycopg.errors.GeneratedAlways):
        with conn.transaction():  # type: ignore[attr-defined]
            conn.execute(  # type: ignore[attr-defined]
                "UPDATE games SET game_date_et = DATE '1999-01-01' WHERE game_id = 100"
            )
    unchanged = conn.execute(  # type: ignore[attr-defined]
        "SELECT game_date_et FROM player_game_stats WHERE game_id = 100"
    ).fetchone()
    assert unchanged["game_date_et"] == game_date


def test_tip_can_cross_midnight_before_any_stat_exists(conn: object) -> None:
    """A postponement onto the next ET date succeeds while the game has no box score."""
    insert_teams(conn)
    original = datetime(2026, 1, 20, 0, 0, tzinfo=UTC)
    postponed = datetime(2026, 1, 20, 5, 30, tzinfo=UTC)
    insert_game(conn, 100, original)
    updated = conn.execute(  # type: ignore[attr-defined]
        """
        UPDATE games SET tip_utc = %s WHERE game_id = 100
        RETURNING game_date_et::text AS game_date
        """,
        (postponed,),
    ).fetchone()
    assert updated["game_date"] == "2026-01-20"


def test_tip_change_across_an_et_date_updates_referencing_stats(conn: object) -> None:
    """A later ET date should follow tip_utc into the stat row that references the game."""
    insert_teams(conn)
    insert_player(conn, 10)
    original = datetime(2026, 1, 20, 0, 0, tzinfo=UTC)
    postponed = datetime(2026, 1, 20, 5, 30, tzinfo=UTC)
    game_date = insert_game(conn, 100, original)
    upsert_player_game_stat(conn, _stat(100, 10, game_date), source="bdl")  # type: ignore[arg-type]
    conn.execute("UPDATE games SET tip_utc = %s WHERE game_id = 100", (postponed,))  # type: ignore[attr-defined]
    game = conn.execute(  # type: ignore[attr-defined]
        "SELECT game_date_et::text AS game_date FROM games WHERE game_id = 100"
    ).fetchone()
    stat = conn.execute(  # type: ignore[attr-defined]
        "SELECT game_date_et::text AS game_date FROM player_game_stats WHERE game_id = 100"
    ).fetchone()
    assert game["game_date"] == "2026-01-20"
    assert stat["game_date"] == "2026-01-20"


@pytest.mark.xfail(
    strict=True,
    reason=(
        "v2 is intentionally NBA-only per finalized design spec; separate DB if WNBA is ever added"
    ),
)
def test_core_tables_carry_a_league_key(conn: object) -> None:
    """Identity tables and ``market_gate`` should be partitionable by league."""
    rows = conn.execute(  # type: ignore[attr-defined]
        """
        SELECT table_name
        FROM information_schema.columns
        WHERE table_schema = 'public' AND column_name = 'league'
        """
    ).fetchall()
    found = {row["table_name"] for row in rows}
    assert {"teams", "players", "games", "market_gate"} <= found


def test_negative_minutes_leave_prior_rows_and_the_connection_usable(conn: object) -> None:
    """A check failure rolls back only its savepoint. A later row in the batch can still commit."""
    insert_teams(conn)
    insert_player(conn, 10)
    insert_player(conn, 11, first_name="B", last_name="Two")
    game_date = insert_game(conn, 100, TIP)
    kept = upsert_player_game_stat(conn, _stat(100, 10, game_date, minutes="8"), source="bdl")  # type: ignore[arg-type]
    assert kept.outcome == "inserted"
    with pytest.raises(psycopg.errors.CheckViolation):
        upsert_player_game_stat(conn, _stat(100, 11, game_date, minutes="-1"), source="bdl")  # type: ignore[arg-type]
    recovered = upsert_player_game_stat(
        conn,  # type: ignore[arg-type]
        _stat(100, 11, game_date, minutes="4", pts="2"),
        source="bdl",
    )
    assert recovered.outcome == "inserted"
    rows = conn.execute(  # type: ignore[attr-defined]
        'SELECT player_id, "min" FROM player_game_stats ORDER BY player_id'
    ).fetchall()
    assert [(row["player_id"], row["min"]) for row in rows] == [
        (10, Decimal("8")),
        (11, Decimal("4")),
    ]
    assert conn.execute("SELECT count(*) AS n FROM stats_quarantine").fetchone()["n"] == 0  # type: ignore[attr-defined]


def test_nan_and_infinite_minutes_are_rejected(conn: object) -> None:
    """Minutes must be a finite number greater than or equal to zero."""
    insert_teams(conn)
    insert_player(conn, 10)
    game_date = insert_game(conn, 100, TIP)
    for minutes in ("NaN", "Infinity"):
        with pytest.raises((psycopg.Error, ValueError)):
            upsert_player_game_stat(conn, _stat(100, 10, game_date, minutes=minutes), source="bdl")  # type: ignore[arg-type]
    stored = conn.execute("SELECT count(*) AS n FROM player_game_stats").fetchone()  # type: ignore[attr-defined]
    assert stored["n"] == 0


def test_null_or_mismatched_game_date_is_rejected_and_not_quarantined(conn: object) -> None:
    """A missing or non-matching ET date raises. It does not enter ``stats_quarantine``."""
    insert_teams(conn)
    insert_player(conn, 10)
    game_date = insert_game(conn, 100, TIP)
    with pytest.raises((AttributeError, ValueError, psycopg.Error)):
        upsert_player_game_stat(
            conn,  # type: ignore[arg-type]
            PlayerGameStat(
                100,
                10,
                None,  # type: ignore[arg-type]
                None,
                Decimal("0"),
                None,
                None,
                None,
                None,
                None,
                None,
                AVAILABLE,
            ),
            source="bdl",
        )
    with pytest.raises(psycopg.errors.NotNullViolation):
        with conn.transaction():  # type: ignore[attr-defined]
            conn.execute(  # type: ignore[attr-defined]
                """
                INSERT INTO player_game_stats (
                    game_id, player_id, game_date_et, starter, "min", available_at
                ) VALUES (100, 10, NULL, NULL, 0, %s)
                """,
                (AVAILABLE,),
            )
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        upsert_player_game_stat(
            conn,  # type: ignore[arg-type]
            _stat(100, 10, game_date + timedelta(days=1)),
            source="bdl",
        )
    assert conn.execute("SELECT count(*) AS n FROM player_game_stats").fetchone()["n"] == 0  # type: ignore[attr-defined]
    assert conn.execute("SELECT count(*) AS n FROM stats_quarantine").fetchone()["n"] == 0  # type: ignore[attr-defined]
    alive = conn.execute("SELECT 1 AS ok").fetchone()  # type: ignore[attr-defined]
    assert alive["ok"] == 1


def test_quarantine_keeps_the_new_payload_and_a_second_date_still_inserts(conn: object) -> None:
    """Repeating a collision replaces the stored payload. A different ET date is a normal insert."""
    insert_teams(conn)
    insert_player(conn, 10)
    first_date = insert_game(conn, 100, TIP)
    insert_game(conn, 200, TIP)
    next_date = insert_game(conn, 300, datetime(2026, 1, 16, 0, 0, tzinfo=UTC))
    upsert_player_game_stat(conn, _stat(100, 10, first_date, pts="5"), source="bdl")  # type: ignore[arg-type]
    first = upsert_player_game_stat(conn, _stat(200, 10, first_date, pts="4"), source="bdl")  # type: ignore[arg-type]
    second = upsert_player_game_stat(conn, _stat(200, 10, first_date, pts="9"), source="bdl")  # type: ignore[arg-type]
    other = upsert_player_game_stat(conn, _stat(300, 10, next_date, pts="7"), source="bdl")  # type: ignore[arg-type]
    assert (first.outcome, second.outcome, other.outcome) == (
        "quarantined",
        "quarantined",
        "inserted",
    )
    quarantined = conn.execute(  # type: ignore[attr-defined]
        "SELECT count(*) AS n, max(raw_payload->>'pts') AS pts FROM stats_quarantine"
    ).fetchone()
    assert quarantined == {"n": 1, "pts": "9"}
    stats = conn.execute(  # type: ignore[attr-defined]
        "SELECT game_id, pts FROM player_game_stats ORDER BY game_id"
    ).fetchall()
    assert [(row["game_id"], row["pts"]) for row in stats] == [
        (100, Decimal("5")),
        (300, Decimal("7")),
    ]


def test_ingest_parameters_are_data_not_sql(conn: object) -> None:
    """A source string that looks like SQL is stored as text and does not drop ``teams``.

    The colliding ``game_id`` does not need a ``games`` row. ``stats_quarantine`` has no
    foreign key, so the payload is kept instead of being discarded.
    """
    insert_teams(conn)
    insert_player(conn, 10)
    game_date = insert_game(conn, 100, TIP)
    source = "bdl'); DROP TABLE teams; --"
    result = upsert_player_game_stat(conn, _stat(100, 10, game_date), source=source)  # type: ignore[arg-type]
    assert result.outcome == "inserted"
    conflict = upsert_player_game_stat(
        conn,  # type: ignore[arg-type]
        _stat(200, 10, game_date, pts="3"),
        source=source,
    )
    assert conflict.outcome == "quarantined"
    stored = conn.execute(  # type: ignore[attr-defined]
        "SELECT source FROM stats_quarantine"
    ).fetchone()
    games = conn.execute("SELECT count(*) AS n FROM games WHERE game_id = 200").fetchone()  # type: ignore[attr-defined]
    assert stored["source"] == source
    assert games["n"] == 0
    assert conn.execute("SELECT count(*) AS n FROM teams").fetchone()["n"] == 2  # type: ignore[attr-defined]


def test_ingest_parameters_are_data_not_sql_when_the_other_game_exists(conn: object) -> None:
    """The quarantine write uses bound parameters after the other game row exists."""
    insert_teams(conn)
    insert_player(conn, 10)
    game_date = insert_game(conn, 100, TIP)
    insert_game(conn, 200, TIP)
    source = "bdl'); DELETE FROM teams; --"
    upsert_player_game_stat(conn, _stat(100, 10, game_date, minutes="1"), source="bdl")  # type: ignore[arg-type]
    quarantined = upsert_player_game_stat(
        conn,  # type: ignore[arg-type]
        _stat(200, 10, game_date, minutes="2", pts="6"),
        source=source,
    )
    assert quarantined.outcome == "quarantined"
    row = conn.execute(  # type: ignore[attr-defined]
        "SELECT source, raw_payload->>'min' AS minutes FROM stats_quarantine"
    ).fetchone()
    assert row == {"source": source, "minutes": "2"}
    assert conn.execute("SELECT count(*) AS n FROM teams").fetchone()["n"] == 2  # type: ignore[attr-defined]


def _seed_concurrent(url: str) -> date:
    """Commit two games on one ET date and return that date. Callers use other connections."""
    with psycopg.connect(url, row_factory=dict_row) as conn:
        insert_teams(conn)
        insert_player(conn, 10)
        insert_player(conn, 11, first_name="B", last_name="Two")
        game_date = insert_game(conn, 100, TIP)
        insert_game(conn, 200, TIP)
        return game_date


def test_concurrent_date_collision_is_quarantined_without_losing_either_row(
    empty_database: str,
) -> None:
    """A second game inserted while the first transaction is open is quarantined after commit."""
    upgrade(empty_database)
    game_date = _seed_concurrent(empty_database)
    started = threading.Event()
    errors: dict[str, str] = {}
    outcome: dict[str, str] = {}

    def hold_first_stat() -> None:
        try:
            with psycopg.connect(empty_database) as conn:
                conn.execute("SET lock_timeout = '8s'")
                with conn.transaction():
                    conn.execute(
                        """
                        INSERT INTO player_game_stats (
                            game_id, player_id, game_date_et, starter, "min", available_at
                        ) VALUES (100, 10, %s, NULL, 5, %s)
                        """,
                        (game_date, AVAILABLE),
                    )
                    started.set()
                    time.sleep(1.0)
        except Exception as exc:
            errors["hold"] = type(exc).__name__

    def race_second_game() -> None:
        try:
            if not started.wait(10):
                raise TimeoutError("first insert did not start")
            time.sleep(0.05)
            with psycopg.connect(empty_database) as conn:
                conn.execute("SET lock_timeout = '8s'")
                result = upsert_player_game_stat(
                    conn,
                    _stat(200, 10, game_date, minutes="9", pts="3"),
                    source="bdl",
                )
                outcome["value"] = result.outcome
        except Exception as exc:
            errors["race"] = type(exc).__name__

    threads = [threading.Thread(target=hold_first_stat), threading.Thread(target=race_second_game)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == {}
    assert outcome["value"] == "quarantined"
    with psycopg.connect(empty_database, row_factory=dict_row) as conn:
        stats = conn.execute(
            'SELECT game_id, "min" FROM player_game_stats ORDER BY game_id'
        ).fetchall()
        quarantined = conn.execute(
            "SELECT game_id, raw_payload->>'min' AS minutes FROM stats_quarantine"
        ).fetchall()
    assert [(row["game_id"], row["min"]) for row in stats] == [(100, Decimal("5"))]
    assert [(row["game_id"], row["minutes"]) for row in quarantined] == [(200, "9")]


def test_concurrent_same_primary_key_updates_instead_of_dropping_the_row(
    empty_database: str,
) -> None:
    """Two writers for one ``(game_id, player_id)`` leave one row, carrying the later values."""
    upgrade(empty_database)
    game_date = _seed_concurrent(empty_database)
    started = threading.Event()
    errors: dict[str, str] = {}
    outcome: dict[str, str] = {}

    def hold_first_stat() -> None:
        try:
            with psycopg.connect(empty_database) as conn:
                conn.execute("SET lock_timeout = '8s'")
                with conn.transaction():
                    conn.execute(
                        """
                        INSERT INTO player_game_stats (
                            game_id, player_id, game_date_et, starter, "min", available_at
                        ) VALUES (100, 11, %s, TRUE, 12, %s)
                        """,
                        (game_date, AVAILABLE),
                    )
                    started.set()
                    time.sleep(1.0)
        except Exception as exc:
            errors["hold"] = type(exc).__name__

    def race_same_key() -> None:
        try:
            if not started.wait(10):
                raise TimeoutError("first insert did not start")
            time.sleep(0.05)
            with psycopg.connect(empty_database) as conn:
                conn.execute("SET lock_timeout = '8s'")
                result = upsert_player_game_stat(
                    conn,
                    _stat(100, 11, game_date, minutes="33", starter=False, pts="40"),
                    source="bdl",
                )
                outcome["value"] = result.outcome
        except Exception as exc:
            errors["race"] = type(exc).__name__

    threads = [threading.Thread(target=hold_first_stat), threading.Thread(target=race_same_key)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == {}
    assert outcome["value"] == "updated"
    with psycopg.connect(empty_database, row_factory=dict_row) as conn:
        rows = conn.execute(
            'SELECT starter, "min", pts FROM player_game_stats WHERE player_id = 11'
        ).fetchall()
    assert rows == [{"starter": False, "min": Decimal("33"), "pts": Decimal("40")}]


def test_legal_american_odds_use_implied_probability_and_reject_zero() -> None:
    """Legal prices convert with the standard formula. Zero is undefined and does not divide."""
    assert american_implied_probability(-110) == Decimal(110) / Decimal(210)
    assert american_implied_probability(110) == Decimal(100) / Decimal(210)
    assert american_implied_probability(-100) == Decimal("0.5")
    assert american_implied_probability(100) == Decimal("0.5")
    assert american_implied_probability(-10000) == Decimal(10000) / Decimal(10100)
    assert american_implied_probability(10000) == Decimal(100) / Decimal(10100)
    with pytest.raises(ValueError, match="undefined"):
        american_implied_probability(0)


def test_american_odds_inside_the_gap_around_zero_are_rejected() -> None:
    """Prices whose absolute value is below 100 are not American odds."""
    for price in (-1, 1, -50, 50, -99, 99):
        with pytest.raises(ValueError):
            american_implied_probability(price)


def test_symmetric_illegal_odds_do_not_steal_the_main_line() -> None:
    """A symmetric illegal price must not beat a balanced legal main line."""
    chosen = select_main_quote(
        [
            _quote("dk", "10.5", 1, 1),
            _quote("dk", "25.5", -110, -110),
        ]
    )
    assert chosen.line == Decimal("25.5")


def test_main_line_prefers_the_devigged_even_price() -> None:
    """The main rung should be the one closest to even money after removing vig."""
    chosen = select_main_quote(
        [
            _quote("alt", "20.5", 300, 280),
            _quote("main", "25.5", -115, -105),
        ]
    )
    assert chosen.line == Decimal("25.5")


def test_median_averages_lines_not_american_odds_or_probabilities() -> None:
    """Extreme prices do not move the median. An odd count returns the middle line, not the mean."""
    balanced = main_ou_median(
        [
            _quote("a", "10", -110, -110),
            _quote("b", "20", -110, -110),
        ]
    )
    extreme = main_ou_median(
        [
            _quote("a", "10", -10000, 10000),
            _quote("b", "20", 10000, -10000),
        ]
    )
    assert balanced.line == extreme.line == Decimal("15.0")
    assert isinstance(extreme.line, Decimal)
    assert extreme.line.as_tuple().exponent == -1
    odd = main_ou_median(
        [
            _quote("a", "10", -110, -110),
            _quote("b", "11", -110, -110),
            _quote("c", "100", -110, -110),
        ]
    )
    assert odd.line == Decimal("11.0")
    assert odd.bdl_overlap_book_count == 3


def test_half_up_rounding_and_one_sided_quotes_still_median_lines() -> None:
    """Averages landing on .25 or .75 round half up. One-sided quotes still contribute lines."""
    quarter = main_ou_median(
        [
            _quote("a", "24.0", -110, -110),
            _quote("b", "24.5", -110, -110),
        ]
    )
    three_quarters = main_ou_median(
        [
            _quote("a", "24.5", -110, -110),
            _quote("b", "25.0", -110, -110),
        ]
    )
    one_sided = main_ou_median(
        [
            _quote("a", "10.5", -110, None),
            _quote("b", "11.0", None, -110),
        ]
    )
    single = main_ou_median([_quote("only", "22.5", -110, -110)])
    assert quarter.line == Decimal("24.5")
    assert three_quarters.line == Decimal("25.0")
    assert one_sided.line == Decimal("11.0")
    assert single.line == Decimal("22.5")
    assert single.book_count == 1
    assert single.vendors == ("only",)


def test_non_finite_lines_are_rejected() -> None:
    """A main-line median has to be a finite points total."""
    with pytest.raises(ValueError):
        main_ou_median([_quote("a", "NaN", -110, -110)])
    with pytest.raises(ValueError):
        main_ou_median(
            [
                _quote("a", "NaN", -110, -110),
                _quote("b", "25.5", -110, -110),
            ]
        )
    with pytest.raises(ValueError):
        main_ou_median([_quote("a", "Infinity", -110, -110)])


def test_overlap_flag_on_a_tied_rung_does_not_depend_on_order() -> None:
    """A book flagged overlap on either tied rung should enter the median."""
    false_then_true = main_ou_median(
        [
            _quote("dk", "25.5", -110, -110, overlap=False),
            _quote("dk", "25.5", -110, -110, overlap=True),
        ]
    )
    true_then_false = main_ou_median(
        [
            _quote("dk", "25.5", -110, -110, overlap=True),
            _quote("dk", "25.5", -110, -110, overlap=False),
        ]
    )
    assert false_then_true.bdl_overlap_book_count == 1
    assert true_then_false.bdl_overlap_book_count == 1
    assert false_then_true.vendors == true_then_false.vendors == ("dk",)


def test_priceless_non_overlap_book_does_not_abort_the_median() -> None:
    """Outsider books that cannot form a price should not discard overlap books."""
    result = main_ou_median(
        [
            _quote("good", "25.5", -110, -110, overlap=True),
            _quote("bad", "10", None, None, overlap=False),
        ]
    )
    assert result.line == Decimal("25.5")
    assert result.book_count == 1
    assert result.bdl_overlap_book_count == 1
    assert result.vendors == ("good",)


def test_undefined_odds_on_an_alternate_rung_keep_the_valid_rung() -> None:
    """One undefined price on an alternate rung should leave the legal rung in play."""
    chosen = select_main_quote(
        [
            _quote("dk", "25.5", -110, -110),
            _quote("dk", "24.5", 0, -110),
        ]
    )
    assert chosen.line == Decimal("25.5")


def _insert_odds(conn: object, line: str, over: int, under: int) -> None:
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO odds_raw (
            game_id, player_id, market, vendor, line, observed_at,
            over_odds, under_odds, snapshot_point, market_type, available_at
        ) VALUES (
            100, 10, 'pts', 'book', %s, %s,
            %s, %s, '12h', 'over_under', %s
        )
        """,
        (Decimal(line), AVAILABLE, over, under, AVAILABLE),
    )


def test_truncate_cannot_bypass_odds_raw_append_only(conn: object) -> None:
    """Append-only raw odds should reject ``TRUNCATE`` as well as ``UPDATE`` and ``DELETE``."""
    insert_teams(conn)
    insert_player(conn, 10)
    insert_game(conn, 100, TIP)
    _insert_odds(conn, "25.5", -110, -110)
    with pytest.raises(psycopg.Error):
        conn.execute("TRUNCATE odds_raw")  # type: ignore[attr-defined]
    remaining = conn.execute("SELECT count(*) AS n FROM odds_raw").fetchone()  # type: ignore[attr-defined]
    assert remaining["n"] == 1


def test_odds_raw_rejects_nonstandard_american_prices(conn: object) -> None:
    """Raw over/under prices should be legal American odds or null."""
    insert_teams(conn)
    insert_player(conn, 10)
    insert_game(conn, 100, TIP)
    for line, over, under in (("25.5", 0, -110), ("26.5", 50, -110), ("27.5", -50, -110)):
        with pytest.raises(psycopg.errors.CheckViolation):
            with conn.transaction():  # type: ignore[attr-defined]
                _insert_odds(conn, line, over, under)


def test_odds_median_book_counts_must_match_the_vendor_list(conn: object) -> None:
    """The stored book counts should describe the vendor list."""
    insert_teams(conn)
    insert_player(conn, 10)
    insert_game(conn, 100, TIP)
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(  # type: ignore[attr-defined]
            """
            INSERT INTO odds_median (
                game_id, player_id, market, snapshot_point, tip_utc,
                line, book_count, bdl_overlap_book_count, vendors, available_at
            ) VALUES (100, 10, 'pts', '12h', %s, 25.5, 1, 3, ARRAY['a','b','c'], %s)
            """,
            (TIP, AVAILABLE),
        )


def test_odds_median_line_must_be_finite(conn: object) -> None:
    """The stored median line should be a finite points total."""
    insert_teams(conn)
    insert_player(conn, 10)
    insert_game(conn, 100, TIP)
    with pytest.raises(psycopg.Error):
        conn.execute(  # type: ignore[attr-defined]
            """
            INSERT INTO odds_median (
                game_id, player_id, market, snapshot_point, tip_utc,
                line, book_count, bdl_overlap_book_count, vendors, available_at
            ) VALUES (100, 10, 'pts', '6h', %s, 'NaN'::numeric, 1, 1, ARRAY['a'], %s)
            """,
            (TIP, AVAILABLE),
        )


def test_prediction_versions_follow_market_and_tip_and_a_lone_row_can_change(
    conn: object,
) -> None:
    """Different markets or tips may differ. The only row for a key can move to a new version."""
    insert_teams(conn)
    insert_player(conn, 10)
    insert_game(conn, 100, TIP)
    insert_model(conn, "pts-v1", "pts")
    insert_model(conn, "pts-v2", "pts")
    insert_model(conn, "reb-v1", "reb")
    other_tip = datetime(2026, 1, 16, 2, 0, tzinfo=UTC)
    _insert_prediction(conn, market="pts", snapshot_point="12h", tip=TIP, model_version="pts-v1")
    _insert_prediction(conn, market="reb", snapshot_point="12h", tip=TIP, model_version="reb-v1")
    _insert_prediction(
        conn, market="pts", snapshot_point="12h", tip=other_tip, model_version="pts-v1"
    )
    conn.execute(  # type: ignore[attr-defined]
        """
        UPDATE prediction_snapshots
        SET model_version = 'pts-v2'
        WHERE market = 'pts' AND tip_utc = %s
        """,
        (other_tip,),
    )
    rows = conn.execute(  # type: ignore[attr-defined]
        """
        SELECT market, model_version
        FROM prediction_snapshots
        ORDER BY market, tip_utc
        """
    ).fetchall()
    assert [(row["market"], row["model_version"]) for row in rows] == [
        ("pts", "pts-v1"),
        ("pts", "pts-v2"),
        ("reb", "reb-v1"),
    ]


def test_model_version_can_rotate_when_every_row_agrees(conn: object) -> None:
    """A consistent version change for one game, market, and tip should commit."""
    insert_teams(conn)
    insert_player(conn, 10)
    insert_player(conn, 11, first_name="B", last_name="Two")
    insert_game(conn, 100, TIP)
    insert_model(conn, "pts-v1", "pts")
    insert_model(conn, "pts-v2", "pts")
    _insert_prediction(
        conn, player_id=10, market="pts", snapshot_point="12h", tip=TIP, model_version="pts-v1"
    )
    _insert_prediction(
        conn, player_id=11, market="pts", snapshot_point="12h", tip=TIP, model_version="pts-v1"
    )
    conn.execute(  # type: ignore[attr-defined]
        """
        UPDATE prediction_snapshots
        SET model_version = 'pts-v2'
        WHERE game_id = 100 AND market = 'pts' AND tip_utc = %s
        """,
        (TIP,),
    )
    versions = conn.execute(  # type: ignore[attr-defined]
        "SELECT DISTINCT model_version FROM prediction_snapshots WHERE market = 'pts'"
    ).fetchall()
    assert [row["model_version"] for row in versions] == ["pts-v2"]


def test_prediction_model_market_must_match_the_snapshot_market(conn: object) -> None:
    """The referenced model should be trained for the snapshot's market."""
    insert_teams(conn)
    insert_player(conn, 10)
    insert_game(conn, 100, TIP)
    insert_model(conn, "reb-v1", "reb")
    with pytest.raises(psycopg.errors.CheckViolation):
        _insert_prediction(
            conn, market="stl", snapshot_point="12h", tip=TIP, model_version="reb-v1"
        )


def test_prediction_snapshots_reject_non_finite_numbers(conn: object) -> None:
    """A snapshot prediction and its edge should both be finite."""
    insert_teams(conn)
    insert_player(conn, 10)
    insert_game(conn, 100, TIP)
    insert_model(conn, "pts-v1", "pts")
    with pytest.raises(psycopg.Error):
        conn.execute(  # type: ignore[attr-defined]
            """
            INSERT INTO prediction_snapshots (
                game_id, player_id, market, snapshot_point, tip_utc, as_of,
                model_version, prediction, line, edge, gate_open, status
            ) VALUES (
                100, 10, 'pts', '12h', %s, %s,
                'pts-v1', 'NaN', 25.5, 'Infinity', TRUE, 'active'
            )
            """,
            (TIP, TIP),
        )


def _insert_prediction(
    conn: object,
    *,
    player_id: int = 10,
    market: str,
    snapshot_point: str,
    tip: datetime,
    model_version: str,
) -> None:
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO prediction_snapshots (
            game_id, player_id, market, snapshot_point, tip_utc, as_of,
            model_version, prediction, line, edge, gate_open, status
        ) VALUES (
            100, %s, %s, %s, %s, %s,
            %s, 26, 25.5, 0.5, TRUE, 'active'
        )
        """,
        (player_id, market, snapshot_point, tip, tip, model_version),
    )


def _catalog(url: str) -> dict[str, list[str]]:
    """List public tables, functions, triggers, sequences, and types."""
    with psycopg.connect(url, row_factory=dict_row) as conn:
        tables = [
            row["tablename"]
            for row in conn.execute(
                """
                SELECT tablename FROM pg_tables
                WHERE schemaname = 'public' ORDER BY tablename
                """
            ).fetchall()
        ]
        functions = [
            row["proname"]
            for row in conn.execute(
                """
                SELECT p.proname
                FROM pg_proc AS p
                JOIN pg_namespace AS n ON n.oid = p.pronamespace
                WHERE n.nspname = 'public'
                ORDER BY p.proname
                """
            ).fetchall()
        ]
        triggers = [
            row["tgname"]
            for row in conn.execute(
                """
                SELECT t.tgname
                FROM pg_trigger AS t
                JOIN pg_class AS c ON c.oid = t.tgrelid
                JOIN pg_namespace AS n ON n.oid = c.relnamespace
                WHERE n.nspname = 'public' AND NOT t.tgisinternal
                ORDER BY t.tgname
                """
            ).fetchall()
        ]
        sequences = [
            row["relname"]
            for row in conn.execute(
                """
                SELECT c.relname
                FROM pg_class AS c
                JOIN pg_namespace AS n ON n.oid = c.relnamespace
                WHERE n.nspname = 'public' AND c.relkind = 'S'
                ORDER BY c.relname
                """
            ).fetchall()
        ]
        types = [
            row["typname"]
            for row in conn.execute(
                """
                SELECT t.typname
                FROM pg_type AS t
                JOIN pg_namespace AS n ON n.oid = t.typnamespace
                WHERE n.nspname = 'public'
                ORDER BY t.typname
                """
            ).fetchall()
        ]
    return {
        "tables": tables,
        "functions": functions,
        "triggers": triggers,
        "sequences": sequences,
        "types": types,
    }


def _seed_every_table(url: str) -> None:
    """Insert one committed row into every application table."""
    with psycopg.connect(url, row_factory=dict_row) as conn:
        insert_teams(conn)
        insert_player(conn, 10)
        game_date = insert_game(conn, 100, TIP)
        insert_model(conn, "pts-v1", "pts")
        conn.execute(
            """
            INSERT INTO player_game_stats (
                game_id, player_id, game_date_et, starter, "min", pts, available_at
            ) VALUES (100, 10, %s, NULL, 0, 1, %s)
            """,
            (game_date, AVAILABLE),
        )
        conn.execute(
            """
            INSERT INTO stats_quarantine (
                player_id, game_date_et, game_id, conflict_reason, source, raw_payload
            ) VALUES (10, %s, 999, 'probe', 'bdl', '{}'::jsonb)
            """,
            (game_date,),
        )
        conn.execute(
            """
            INSERT INTO injury_reports (url, published_at_et, sha256, s3_key, parse_status)
            VALUES ('https://example.test/report', %s, 'abc', 's3://reports/1', 'ok')
            """,
            (AVAILABLE,),
        )
        conn.execute(
            """
            INSERT INTO injury_report_rows (report_id, team_id, player_raw, player_id)
            SELECT report_id, 1, 'A One', 10 FROM injury_reports
            """
        )
        conn.execute(
            """
            INSERT INTO odds_raw (
                game_id, player_id, market, vendor, line, observed_at,
                over_odds, under_odds, snapshot_point, market_type, available_at
            ) VALUES (100, 10, 'pts', 'book', 25.5, %s, -110, -110, '12h', 'over_under', %s)
            """,
            (AVAILABLE, AVAILABLE),
        )
        conn.execute(
            """
            INSERT INTO odds_median (
                game_id, player_id, market, snapshot_point, tip_utc,
                line, book_count, bdl_overlap_book_count, vendors, available_at
            ) VALUES (100, 10, 'pts', '12h', %s, 25.5, 1, 1, ARRAY['book'], %s)
            """,
            (TIP, AVAILABLE),
        )
        conn.execute(
            """
            INSERT INTO snapshot_runs (game_id, snapshot_point, tip_utc, target_at, status)
            VALUES (100, '12h', %s, %s, 'superseded')
            """,
            (TIP, TIP),
        )
        conn.execute(
            """
            INSERT INTO prediction_snapshots (
                game_id, player_id, market, snapshot_point, tip_utc, as_of,
                model_version, prediction, line, edge, gate_open, status
            ) VALUES (
                100, 10, 'pts', '12h', %s, %s, 'pts-v1', 26, 25.5, 0.5, TRUE, 'superseded'
            )
            """,
            (TIP, TIP),
        )
        conn.execute(
            """
            INSERT INTO market_gate (market, snapshot_point, decided_at, passed, n)
            VALUES ('pts', '12h', %s, TRUE, 10)
            """,
            (AVAILABLE,),
        )
        conn.execute(
            """
            INSERT INTO experiment_ledger (run_id, family, split, metrics)
            VALUES ('probe-run', 'baseline', 'time', '{}'::jsonb)
            """
        )


def test_downgrade_removes_application_objects_even_when_rows_exist(empty_database: str) -> None:
    """Upgrade, load every table, downgrade, and upgrade again leave no application leftovers."""
    upgrade(empty_database)
    upgrade(empty_database)
    _seed_every_table(empty_database)
    downgrade(empty_database)
    catalog = _catalog(empty_database)
    assert catalog["tables"] == ["alembic_version"]
    assert catalog["functions"] == []
    assert catalog["triggers"] == []
    assert catalog["sequences"] == []
    assert catalog["types"] == ["_alembic_version", "alembic_version"]
    upgrade(empty_database)
    downgrade(empty_database)
    downgrade(empty_database)
    assert _catalog(empty_database)["tables"] == ["alembic_version"]
    assert _catalog(empty_database)["functions"] == []


def test_percent_in_a_url_survives_configparser_and_a_live_upgrade(admin_url: str) -> None:
    """A password that contains ``%`` is escaped for ConfigParser and still migrates."""
    user = "role"
    password = quote_plus("a%b")
    host = "127.0.0.1:5441"
    name = "dbname"
    scheme = "postgresql://"
    auth = user + ":" + password + "@"
    raw = scheme + auth + host + "/" + name
    converted = to_sqlalchemy_url(raw)
    cfg = Config()
    cfg.set_main_option("sqlalchemy.url", converted.replace("%", "%%"))
    assert cfg.get_main_option("sqlalchemy.url") == converted

    parts = urlsplit(admin_url)
    role = "qa_pct_pr5"
    dbname = "qa_pct_pr5_db"
    secret = "a%b"
    with psycopg.connect(admin_url, autocommit=True) as conn:
        conn.execute(f'DROP DATABASE IF EXISTS "{dbname}" WITH (FORCE)')
        conn.execute(f"DROP ROLE IF EXISTS {role}")
        conn.execute(
            psycopg.sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                psycopg.sql.Identifier(role),
                psycopg.sql.Literal(secret),
            )
        )
        conn.execute(
            psycopg.sql.SQL("CREATE DATABASE {} OWNER {}").format(
                psycopg.sql.Identifier(dbname),
                psycopg.sql.Identifier(role),
            )
        )
    netloc = role + ":" + quote_plus(secret) + "@" + (parts.hostname or "") + ":" + str(parts.port)
    role_url = urlunsplit((parts.scheme, netloc, "/" + dbname, "", ""))
    try:
        upgrade(role_url)
        downgrade(role_url)
        upgrade(role_url)
        assert "player_game_stats" in _catalog(role_url)["tables"]
    finally:
        with psycopg.connect(admin_url, autocommit=True) as conn:
            conn.execute(f'DROP DATABASE IF EXISTS "{dbname}" WITH (FORCE)')
            conn.execute(f"DROP ROLE IF EXISTS {role}")


def test_migrate_rejects_a_non_postgres_url() -> None:
    """``to_sqlalchemy_url`` only accepts postgres URLs."""
    with pytest.raises(ValueError, match="postgresql URL"):
        to_sqlalchemy_url("mysql://example")


def test_ci_postgres_service_is_healthy_and_data_guard_remains() -> None:
    """The python job runs Postgres 16 with a health check, and data-guard still scans the tree."""
    text = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text()
    assert "image: postgres:16\n" in text
    assert "pg_isready -U sports -d sports_lab" in text
    assert "--health-interval 10s" in text
    assert "--health-timeout 5s" in text
    assert "--health-retries 5" in text
    assert "PGHOST: localhost" in text
    assert "\n  data-guard:\n" in text
    assert "scripts/check_no_data.py" in text
    assert "secrets." not in text
    assert "pull_request_target" not in text
