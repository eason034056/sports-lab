"""Live Postgres checks for the core tables, constraints, and snapshot rules."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from db.constants import MARKETS, SNAPSHOT_POINTS
from db.median import VendorQuote, main_ou_median
from support import insert_game, insert_model, insert_player, insert_teams

EXPECTED_COLUMNS: dict[str, dict[str, tuple[str, str]]] = {
    "teams": {
        "team_id": ("bigint", "NO"),
        "abbreviation": ("text", "NO"),
        "full_name": ("text", "NO"),
        "conference": ("text", "YES"),
        "division": ("text", "YES"),
    },
    "players": {
        "player_id": ("bigint", "NO"),
        "first_name": ("text", "NO"),
        "last_name": ("text", "NO"),
        "full_name": ("text", "NO"),
        "position": ("text", "YES"),
        "team_id": ("bigint", "YES"),
    },
    "games": {
        "game_id": ("bigint", "NO"),
        "season": ("text", "NO"),
        "season_type": ("text", "NO"),
        "tip_utc": ("timestamp with time zone", "NO"),
        "game_date_et": ("date", "NO"),
        "status": ("text", "YES"),
        "home_team_id": ("bigint", "NO"),
        "away_team_id": ("bigint", "NO"),
        "available_at": ("timestamp with time zone", "NO"),
    },
    "player_game_stats": {
        "game_id": ("bigint", "NO"),
        "player_id": ("bigint", "NO"),
        "game_date_et": ("date", "NO"),
        "starter": ("boolean", "YES"),
        "min": ("numeric", "NO"),
        "pts": ("numeric", "YES"),
        "reb": ("numeric", "YES"),
        "ast": ("numeric", "YES"),
        "fg3m": ("numeric", "YES"),
        "stl": ("numeric", "YES"),
        "blk": ("numeric", "YES"),
        "available_at": ("timestamp with time zone", "NO"),
        "team_id": ("bigint", "YES"),
    },
    "stats_quarantine": {
        "player_id": ("bigint", "NO"),
        "game_date_et": ("date", "NO"),
        "game_id": ("bigint", "NO"),
        "conflict_reason": ("text", "NO"),
        "source": ("text", "NO"),
        "raw_payload": ("jsonb", "YES"),
        "created_at": ("timestamp with time zone", "NO"),
    },
    "injury_reports": {
        "report_id": ("bigint", "NO"),
        "url": ("text", "NO"),
        "published_at_et": ("timestamp with time zone", "NO"),
        "sha256": ("text", "NO"),
        "s3_key": ("text", "NO"),
        "parse_status": ("text", "NO"),
    },
    "injury_report_rows": {
        "report_id": ("bigint", "NO"),
        "team_id": ("bigint", "NO"),
        "player_raw": ("text", "NO"),
        "player_id": ("bigint", "YES"),
        "status": ("text", "YES"),
        "reason": ("text", "YES"),
        "match_method": ("text", "YES"),
    },
    "odds_raw": {
        "game_id": ("bigint", "NO"),
        "player_id": ("bigint", "NO"),
        "market": ("text", "NO"),
        "vendor": ("text", "NO"),
        "line": ("numeric", "NO"),
        "observed_at": ("timestamp with time zone", "NO"),
        "over_odds": ("integer", "YES"),
        "under_odds": ("integer", "YES"),
        "bdl_updated_at": ("timestamp with time zone", "YES"),
        "snapshot_point": ("text", "NO"),
        "market_type": ("text", "NO"),
        "available_at": ("timestamp with time zone", "NO"),
    },
    "odds_median": {
        "game_id": ("bigint", "NO"),
        "player_id": ("bigint", "NO"),
        "market": ("text", "NO"),
        "snapshot_point": ("text", "NO"),
        "tip_utc": ("timestamp with time zone", "NO"),
        "line": ("numeric", "NO"),
        "book_count": ("integer", "NO"),
        "bdl_overlap_book_count": ("integer", "NO"),
        "vendors": ("ARRAY", "NO"),
        "available_at": ("timestamp with time zone", "NO"),
    },
    "model_versions": {
        "version": ("text", "NO"),
        "market": ("text", "NO"),
        "family": ("text", "NO"),
        "trained_through": ("date", "NO"),
        "code_sha": ("text", "NO"),
        "feature_hash": ("text", "NO"),
        "metrics": ("jsonb", "NO"),
        "s3_uri": ("text", "NO"),
        "status": ("text", "NO"),
        "created_at": ("timestamp with time zone", "NO"),
    },
    "snapshot_runs": {
        "game_id": ("bigint", "NO"),
        "snapshot_point": ("text", "NO"),
        "tip_utc": ("timestamp with time zone", "NO"),
        "target_at": ("timestamp with time zone", "NO"),
        "started_at": ("timestamp with time zone", "YES"),
        "published_at": ("timestamp with time zone", "YES"),
        "status": ("text", "NO"),
        "json_key": ("text", "YES"),
    },
    "prediction_snapshots": {
        "game_id": ("bigint", "NO"),
        "player_id": ("bigint", "NO"),
        "market": ("text", "NO"),
        "snapshot_point": ("text", "NO"),
        "tip_utc": ("timestamp with time zone", "NO"),
        "as_of": ("timestamp with time zone", "NO"),
        "model_version": ("text", "NO"),
        "prediction": ("double precision", "NO"),
        "line": ("numeric", "YES"),
        "edge": ("double precision", "YES"),
        "gate_open": ("boolean", "NO"),
        "status": ("text", "NO"),
    },
    "market_gate": {
        "market": ("text", "NO"),
        "snapshot_point": ("text", "NO"),
        "decided_at": ("timestamp with time zone", "NO"),
        "passed": ("boolean", "NO"),
        "n": ("integer", "NO"),
        "hit_rate": ("double precision", "YES"),
        "ci_low": ("double precision", "YES"),
        "mae": ("double precision", "YES"),
        "naive_mae": ("double precision", "YES"),
        "evidence_uri": ("text", "YES"),
    },
    "experiment_ledger": {
        "run_id": ("text", "NO"),
        "family": ("text", "NO"),
        "ladder_step": ("text", "YES"),
        "ewma": ("jsonb", "YES"),
        "half_life_years": ("double precision", "YES"),
        "split": ("text", "NO"),
        "metrics": ("jsonb", "NO"),
        "created_at": ("timestamp with time zone", "NO"),
    },
    "prop_line_observations": {
        "game_id": ("bigint", "NO"),
        "player_id": ("bigint", "NO"),
        "market": ("text", "NO"),
        "vendor": ("text", "NO"),
        "line": ("numeric", "NO"),
        "tip_utc": ("timestamp with time zone", "NO"),
        "snapshot_point": ("text", "NO"),
        "observed_at": ("timestamp with time zone", "NO"),
        "over_odds": ("integer", "YES"),
        "under_odds": ("integer", "YES"),
        "bdl_updated_at": ("timestamp with time zone", "YES"),
        "market_type": ("text", "NO"),
        "available_at": ("timestamp with time zone", "NO"),
    },
    "bdl_opening_props": {
        "game_id": ("bigint", "NO"),
        "player_id": ("bigint", "NO"),
        "market": ("text", "NO"),
        "vendor": ("text", "NO"),
        "line": ("numeric", "NO"),
        "opened_at": ("timestamp with time zone", "NO"),
        "over_odds": ("integer", "YES"),
        "under_odds": ("integer", "YES"),
        "market_type": ("text", "NO"),
        "available_at": ("timestamp with time zone", "NO"),
    },
}

PRIMARY_KEYS = {
    "teams": ["team_id"],
    "players": ["player_id"],
    "games": ["game_id"],
    "player_game_stats": ["game_id", "player_id"],
    "stats_quarantine": ["player_id", "game_date_et", "game_id"],
    "injury_reports": ["report_id"],
    "injury_report_rows": ["report_id", "team_id", "player_raw"],
    "odds_raw": ["game_id", "player_id", "market", "vendor", "line", "observed_at"],
    "odds_median": ["game_id", "player_id", "market", "snapshot_point", "tip_utc"],
    "model_versions": ["version"],
    "snapshot_runs": ["game_id", "snapshot_point", "tip_utc"],
    "prediction_snapshots": ["game_id", "player_id", "market", "snapshot_point", "tip_utc"],
    "market_gate": ["market", "snapshot_point", "decided_at"],
    "experiment_ledger": ["run_id"],
    "prop_line_observations": [
        "game_id",
        "player_id",
        "market",
        "vendor",
        "line",
        "tip_utc",
        "snapshot_point",
    ],
    "bdl_opening_props": ["game_id", "player_id", "market", "vendor"],
}

ET_CASES = [
    (datetime(2026, 1, 15, 4, 30, tzinfo=UTC), "2026-01-14"),
    (datetime(2026, 1, 15, 5, 0, tzinfo=UTC), "2026-01-15"),
    (datetime(2026, 7, 15, 3, 30, tzinfo=UTC), "2026-07-14"),
    (datetime(2026, 7, 15, 4, 0, tzinfo=UTC), "2026-07-15"),
    (datetime(2026, 3, 8, 6, 30, tzinfo=UTC), "2026-03-08"),
    (datetime(2026, 3, 8, 7, 30, tzinfo=UTC), "2026-03-08"),
    (datetime(2026, 3, 8, 4, 30, tzinfo=UTC), "2026-03-07"),
    (datetime(2026, 11, 1, 3, 30, tzinfo=UTC), "2026-10-31"),
    (datetime(2026, 11, 1, 4, 30, tzinfo=UTC), "2026-11-01"),
    (datetime(2026, 11, 1, 6, 30, tzinfo=UTC), "2026-11-01"),
]


def _columns(conn: object) -> dict[str, dict[str, tuple[str, str]]]:
    rows = conn.execute(  # type: ignore[attr-defined]
        """
        SELECT table_name, column_name, data_type, udt_name, is_nullable
        FROM information_schema.columns
        WHERE table_schema = 'public'
        ORDER BY table_name, ordinal_position
        """
    ).fetchall()
    found: dict[str, dict[str, tuple[str, str]]] = {}
    for row in rows:
        data_type = "ARRAY" if row["udt_name"] == "_text" else row["data_type"]
        found.setdefault(row["table_name"], {})[row["column_name"]] = (
            data_type,
            row["is_nullable"],
        )
    return found


def _primary_key(conn: object, table: str) -> list[str]:
    rows = conn.execute(  # type: ignore[attr-defined]
        """
        SELECT kcu.column_name
        FROM information_schema.table_constraints AS tc
        JOIN information_schema.key_column_usage AS kcu
          ON tc.constraint_name = kcu.constraint_name
         AND tc.table_schema = kcu.table_schema
        WHERE tc.table_schema = 'public'
          AND tc.table_name = %s
          AND tc.constraint_type = 'PRIMARY KEY'
        ORDER BY kcu.ordinal_position
        """,
        (table,),
    ).fetchall()
    return [row["column_name"] for row in rows]


def test_information_schema_matches_core_tables(conn: object) -> None:
    """Every core table has the contracted columns, nullability, and primary key."""
    actual = _columns(conn)
    assert set(actual) - {"alembic_version"} == set(EXPECTED_COLUMNS)
    mismatches = []
    for table, columns in EXPECTED_COLUMNS.items():
        if set(actual[table]) != set(columns):
            mismatches.append((table, sorted(set(actual[table]) ^ set(columns))))
        for name, spec in columns.items():
            if actual[table].get(name) != spec:
                mismatches.append((table, name, spec, actual[table].get(name)))
        if _primary_key(conn, table) != PRIMARY_KEYS[table]:
            mismatches.append((table, "pk", PRIMARY_KEYS[table], _primary_key(conn, table)))
    assert mismatches == []


def test_no_probability_column_exists(conn: object) -> None:
    """Prediction rows store a point prediction and an edge, never a probability."""
    rows = conn.execute(  # type: ignore[attr-defined]
        """
        SELECT table_schema, table_name, column_name
        FROM information_schema.columns
        WHERE table_schema NOT IN ('pg_catalog', 'information_schema')
          AND (
            column_name ILIKE '%p_over%'
            OR column_name ILIKE '%p_under%'
            OR column_name ILIKE '%probability%'
            OR column_name ILIKE '%prob%'
          )
        """
    ).fetchall()
    assert rows == []


def test_game_date_et_follows_new_york_across_midnight_and_dst(conn: object) -> None:
    """game_date_et is the America/New_York calendar date of tip_utc."""
    insert_teams(conn)
    for index, (tip, expected) in enumerate(ET_CASES, start=1):
        game_date = insert_game(conn, index, tip)
        assert str(game_date) == expected

    updated = conn.execute(  # type: ignore[attr-defined]
        """
        UPDATE games
        SET tip_utc = %s
        WHERE game_id = 1
        RETURNING game_date_et::text AS game_date_et
        """,
        (datetime(2026, 1, 15, 5, 30, tzinfo=UTC),),
    ).fetchone()
    assert updated["game_date_et"] == "2026-01-15"

    conn.execute("SET TIME ZONE 'America/Los_Angeles'")  # type: ignore[attr-defined]
    pacific_session = insert_game(conn, 900, datetime(2026, 1, 15, 5, 30, tzinfo=UTC))
    assert str(pacific_session) == "2026-01-15"


def test_callers_cannot_write_game_date_et(conn: object) -> None:
    """The ET date is generated. Inserts and updates cannot supply a different date."""
    import psycopg

    insert_teams(conn)
    with pytest.raises(psycopg.errors.GeneratedAlways):
        with conn.transaction():  # type: ignore[attr-defined]
            conn.execute(  # type: ignore[attr-defined]
                """
                INSERT INTO games (
                    game_id, season, season_type, tip_utc, game_date_et, status,
                    home_team_id, away_team_id, available_at
                ) VALUES (
                    1, '2025-26', 'regular', %s, DATE '1999-01-01', 'Final',
                    1, 2, %s
                )
                """,
                (datetime(2026, 1, 15, 0, 0, tzinfo=UTC),) * 2,
            )
    insert_game(conn, 1, datetime(2026, 1, 15, 0, 0, tzinfo=UTC))
    with pytest.raises(psycopg.errors.GeneratedAlways):
        with conn.transaction():  # type: ignore[attr-defined]
            conn.execute(  # type: ignore[attr-defined]
                "UPDATE games SET game_date_et = DATE '1999-01-01' WHERE game_id = 1"
            )


def test_player_position_accepts_bdl_values_and_null(conn: object) -> None:
    """BDL position strings and a missing position are both valid."""
    insert_teams(conn)
    for player_id, position in enumerate([None, "G", "F", "C", "G-F", "F-C"], start=1):
        insert_player(
            conn, player_id, position=position, first_name=f"P{player_id}", last_name="Test"
        )
    rows = conn.execute(  # type: ignore[attr-defined]
        "SELECT player_id, position FROM players ORDER BY player_id"
    ).fetchall()
    assert [row["position"] for row in rows] == [None, "G", "F", "C", "G-F", "F-C"]


def test_injury_rows_keep_unmatched_player_text(conn: object) -> None:
    """An unmatched injury row keeps player_raw and leaves player_id null."""
    import psycopg

    insert_teams(conn)
    insert_player(conn, 10)
    report = conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO injury_reports (url, published_at_et, sha256, s3_key, parse_status)
        VALUES ('https://example.com/report-1', %s, 'abc', 's3://reports/1', 'ok')
        RETURNING report_id
        """,
        (datetime(2026, 1, 15, 17, 0, tzinfo=UTC),),
    ).fetchone()
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO injury_report_rows (
            report_id, team_id, player_raw, player_id, status, reason, match_method
        ) VALUES (%s, 1, 'John Doe', NULL, 'Out', 'ankle', 'unmatched')
        """,
        (report["report_id"],),
    )
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO injury_report_rows (
            report_id, team_id, player_raw, player_id, status, reason, match_method
        ) VALUES (%s, 1, 'Jayson Tatum', 10, 'Available', NULL, 'exact')
        """,
        (report["report_id"],),
    )
    rows = conn.execute(  # type: ignore[attr-defined]
        """
        SELECT player_raw, player_id
        FROM injury_report_rows
        ORDER BY player_raw
        """
    ).fetchall()
    assert rows == [
        {"player_raw": "Jayson Tatum", "player_id": 10},
        {"player_raw": "John Doe", "player_id": None},
    ]
    with pytest.raises(psycopg.errors.CheckViolation):
        with conn.transaction():  # type: ignore[attr-defined]
            conn.execute(  # type: ignore[attr-defined]
                """
                INSERT INTO injury_reports (url, published_at_et, sha256, s3_key, parse_status)
                VALUES ('https://example.com/bad', %s, 'def', 's3://reports/bad', 'partial')
                """,
                (datetime(2026, 1, 15, 18, 0, tzinfo=UTC),),
            )


def test_odds_raw_keeps_every_ladder_rung_and_rejects_other_market_types(conn: object) -> None:
    """The primary key includes line, and market_type must be over_under."""
    import psycopg

    insert_teams(conn)
    insert_player(conn, 10)
    tip = datetime(2026, 1, 15, 0, 0, tzinfo=UTC)
    insert_game(conn, 100, tip)
    observed = datetime(2026, 1, 14, 12, 0, tzinfo=UTC)
    for line in (Decimal("24.5"), Decimal("25.5"), Decimal("26.5")):
        conn.execute(  # type: ignore[attr-defined]
            """
            INSERT INTO odds_raw (
                game_id, player_id, market, vendor, line, observed_at,
                over_odds, under_odds, bdl_updated_at, snapshot_point,
                market_type, available_at
            ) VALUES (
                100, 10, 'pts', 'draftkings', %s, %s,
                -110, -110, %s, '12h', 'over_under', %s
            )
            """,
            (line, observed, observed, observed),
        )
    stored = conn.execute(  # type: ignore[attr-defined]
        """
        SELECT line
        FROM odds_raw
        WHERE game_id = 100 AND player_id = 10
        ORDER BY line
        """
    ).fetchall()
    assert [row["line"] for row in stored] == [
        Decimal("24.5"),
        Decimal("25.5"),
        Decimal("26.5"),
    ]
    with pytest.raises(psycopg.errors.CheckViolation):
        with conn.transaction():  # type: ignore[attr-defined]
            conn.execute(  # type: ignore[attr-defined]
                """
                INSERT INTO odds_raw (
                    game_id, player_id, market, vendor, line, observed_at,
                    over_odds, under_odds, snapshot_point, market_type, available_at
                ) VALUES (
                    100, 10, 'pts', 'draftkings', 30, %s,
                    -110, -110, '12h', 'milestone', %s
                )
                """,
                (observed, observed),
            )
    with pytest.raises(psycopg.errors.RaiseException):
        with conn.transaction():  # type: ignore[attr-defined]
            conn.execute("UPDATE odds_raw SET over_odds = -120 WHERE game_id = 100")  # type: ignore[attr-defined]
    with pytest.raises(psycopg.errors.RaiseException):
        with conn.transaction():  # type: ignore[attr-defined]
            conn.execute("DELETE FROM odds_raw WHERE game_id = 100")  # type: ignore[attr-defined]


def test_odds_median_requires_overlap_books_and_stores_the_main_line(conn: object) -> None:
    """book_count and bdl_overlap_book_count must both be at least 1."""
    import psycopg

    insert_teams(conn)
    insert_player(conn, 10)
    tip = datetime(2026, 1, 15, 0, 0, tzinfo=UTC)
    postponed = datetime(2026, 1, 16, 0, 0, tzinfo=UTC)
    insert_game(conn, 100, tip)
    median = main_ou_median(
        [
            VendorQuote("fanduel", Decimal("24.5"), -110, -110, True),
            VendorQuote("draftkings", Decimal("25.5"), -110, -110, True),
        ]
    )
    assert median.line == Decimal("25.0")
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO odds_median (
            game_id, player_id, market, snapshot_point, tip_utc,
            line, book_count, bdl_overlap_book_count, vendors, available_at
        ) VALUES (100, 10, 'pts', '6h', %s, %s, %s, %s, %s, %s)
        """,
        (
            tip,
            median.line,
            median.book_count,
            median.bdl_overlap_book_count,
            list(median.vendors),
            tip,
        ),
    )
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO odds_median (
            game_id, player_id, market, snapshot_point, tip_utc,
            line, book_count, bdl_overlap_book_count, vendors, available_at
        ) VALUES (100, 10, 'pts', '6h', %s, 26.5, 1, 1, ARRAY['fanduel'], %s)
        """,
        (postponed, postponed),
    )
    stored = conn.execute(  # type: ignore[attr-defined]
        "SELECT tip_utc, line FROM odds_median ORDER BY tip_utc"
    ).fetchall()
    assert len(stored) == 2
    assert stored[0]["line"] == Decimal("25.0")
    with pytest.raises(psycopg.errors.CheckViolation):
        with conn.transaction():  # type: ignore[attr-defined]
            conn.execute(  # type: ignore[attr-defined]
                """
                INSERT INTO odds_median (
                    game_id, player_id, market, snapshot_point, tip_utc,
                    line, book_count, bdl_overlap_book_count, vendors, available_at
                ) VALUES (100, 10, 'pts', '3h', %s, 25.5, 2, 0, ARRAY['x'], %s)
                """,
                (tip, tip),
            )
    with pytest.raises(psycopg.errors.CheckViolation):
        with conn.transaction():  # type: ignore[attr-defined]
            conn.execute(  # type: ignore[attr-defined]
                """
                INSERT INTO odds_median (
                    game_id, player_id, market, snapshot_point, tip_utc,
                    line, book_count, bdl_overlap_book_count, vendors, available_at
                ) VALUES (100, 10, 'pts', '1h', %s, 25.5, 0, 1, ARRAY['x'], %s)
                """,
                (tip, tip),
            )


def test_snapshot_runs_and_predictions_keep_tip_and_superseded_status(conn: object) -> None:
    """The same game and snapshot point can exist once per tip time, including superseded."""
    import psycopg

    insert_teams(conn)
    insert_player(conn, 10)
    insert_player(conn, 11, first_name="Jalen", last_name="Brunson", position="G")
    original_tip = datetime(2026, 1, 15, 0, 0, tzinfo=UTC)
    postponed_tip = datetime(2026, 1, 16, 2, 0, tzinfo=UTC)
    insert_game(conn, 100, postponed_tip)
    insert_model(conn, "pts-v1", "pts")
    insert_model(conn, "pts-v2", "pts")
    for tip, status in ((original_tip, "superseded"), (postponed_tip, "done")):
        conn.execute(  # type: ignore[attr-defined]
            """
            INSERT INTO snapshot_runs (
                game_id, snapshot_point, tip_utc, target_at, status, json_key
            ) VALUES (100, '12h', %s, %s, %s, 'snapshots/100.json')
            """,
            (tip, tip, status),
        )
    runs = conn.execute(  # type: ignore[attr-defined]
        "SELECT tip_utc, status FROM snapshot_runs ORDER BY tip_utc"
    ).fetchall()
    assert [row["status"] for row in runs] == ["superseded", "done"]

    for point in SNAPSHOT_POINTS:
        _insert_prediction(
            conn,
            player_id=10,
            snapshot_point=point,
            tip=postponed_tip,
            model_version="pts-v1",
            status="active",
        )
    _insert_prediction(
        conn,
        player_id=11,
        snapshot_point="12h",
        tip=postponed_tip,
        model_version="pts-v1",
        status="active",
    )
    _insert_prediction(
        conn,
        player_id=10,
        snapshot_point="12h",
        tip=original_tip,
        model_version="pts-v2",
        status="superseded",
    )
    stored = conn.execute(  # type: ignore[attr-defined]
        """
        SELECT snapshot_point, model_version, status
        FROM prediction_snapshots
        WHERE player_id = 10 AND tip_utc = %s
        ORDER BY snapshot_point
        """,
        (postponed_tip,),
    ).fetchall()
    assert len(stored) == 4
    assert {row["model_version"] for row in stored} == {"pts-v1"}

    with pytest.raises(psycopg.errors.CheckViolation):
        with conn.transaction():  # type: ignore[attr-defined]
            _insert_prediction(
                conn,
                player_id=10,
                snapshot_point="6h",
                tip=original_tip,
                model_version="pts-v1",
                status="active",
            )
    with pytest.raises(psycopg.errors.CheckViolation):
        with conn.transaction():  # type: ignore[attr-defined]
            conn.execute(  # type: ignore[attr-defined]
                """
                INSERT INTO snapshot_runs (
                    game_id, snapshot_point, tip_utc, target_at, status
                ) VALUES (100, '6h', %s, %s, 'pending')
                """,
                (postponed_tip, postponed_tip),
            )


def test_prediction_snapshot_points_share_one_model_version(conn: object) -> None:
    """A second snapshot point for the same game, market, and tip cannot change models."""
    import psycopg

    insert_teams(conn)
    insert_player(conn, 10)
    tip = datetime(2026, 1, 15, 0, 0, tzinfo=UTC)
    insert_game(conn, 100, tip)
    insert_model(conn, "pts-v1", "pts")
    insert_model(conn, "pts-v2", "pts")
    _insert_prediction(
        conn,
        player_id=10,
        snapshot_point="12h",
        tip=tip,
        model_version="pts-v1",
        status="active",
    )
    with pytest.raises(psycopg.errors.CheckViolation):
        with conn.transaction():  # type: ignore[attr-defined]
            _insert_prediction(
                conn,
                player_id=10,
                snapshot_point="6h",
                tip=tip,
                model_version="pts-v2",
                status="active",
            )
    _insert_prediction(
        conn,
        player_id=10,
        snapshot_point="6h",
        tip=tip,
        model_version="pts-v1",
        status="active",
    )


def test_market_gate_stores_all_forty_market_time_rows(conn: object) -> None:
    """Ten markets times four snapshot points fit in one gate decision."""
    import psycopg

    assert len(MARKETS) == 10
    assert list(SNAPSHOT_POINTS) == ["12h", "6h", "3h", "1h"]
    decided_at = datetime(2026, 2, 1, 15, 0, tzinfo=UTC)
    for market in MARKETS:
        for point in SNAPSHOT_POINTS:
            conn.execute(  # type: ignore[attr-defined]
                """
                INSERT INTO market_gate (
                    market, snapshot_point, decided_at, passed, n,
                    hit_rate, ci_low, mae, naive_mae, evidence_uri
                ) VALUES (%s, %s, %s, TRUE, 80, 0.55, 0.5, 4.0, 5.0, 's3://gates/example')
                """,
                (market, point, decided_at),
            )
    count = conn.execute("SELECT count(*) AS n FROM market_gate").fetchone()  # type: ignore[attr-defined]
    assert count["n"] == 40
    with pytest.raises(psycopg.errors.UniqueViolation):
        with conn.transaction():  # type: ignore[attr-defined]
            conn.execute(  # type: ignore[attr-defined]
                """
                INSERT INTO market_gate (market, snapshot_point, decided_at, passed, n)
                VALUES ('pts', '12h', %s, FALSE, 80)
                """,
                (decided_at,),
            )


def test_experiment_ledger_and_model_status_checks(conn: object) -> None:
    """The ledger stores a run, and model status is limited to the three lifecycle values."""
    import psycopg

    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO experiment_ledger (
            run_id, family, ladder_step, ewma, half_life_years, split, metrics
        ) VALUES (
            'run-1', 'ewma', 'points', '{"alpha": 0.2}'::jsonb, 2.5, 'time',
            '{"mae": 3.1}'::jsonb
        )
        """
    )
    row = conn.execute(  # type: ignore[attr-defined]
        "SELECT family, split, metrics FROM experiment_ledger WHERE run_id = 'run-1'"
    ).fetchone()
    assert row["family"] == "ewma"
    assert row["split"] == "time"
    assert row["metrics"]["mae"] == 3.1
    with pytest.raises(psycopg.errors.CheckViolation):
        with conn.transaction():  # type: ignore[attr-defined]
            conn.execute(  # type: ignore[attr-defined]
                """
                INSERT INTO model_versions (
                    version, market, family, trained_through, code_sha, feature_hash,
                    metrics, s3_uri, status
                ) VALUES (
                    'bad', 'pts', 'baseline', DATE '2026-01-01', 'abc', 'def',
                    '{}'::jsonb, 's3://models/bad', 'shipped'
                )
                """
            )


def _insert_prediction(
    conn: object,
    *,
    player_id: int,
    snapshot_point: str,
    tip: datetime,
    model_version: str,
    status: str,
) -> None:
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO prediction_snapshots (
            game_id, player_id, market, snapshot_point, tip_utc,
            as_of, model_version, prediction, line, edge, gate_open, status
        ) VALUES (
            100, %s, 'pts', %s, %s,
            %s, %s, 26.0, 25.5, 0.5, TRUE, %s
        )
        """,
        (player_id, snapshot_point, tip, tip, model_version, status),
    )
