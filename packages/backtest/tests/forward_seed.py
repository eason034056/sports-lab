"""Synthetic 2026-27 rows for the forward-test report. No live season data."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

TIP = datetime(2026, 11, 12, 0, 0, tzinfo=UTC)
AS_OF_12H = TIP - timedelta(hours=12)
REPORT_AS_OF = datetime(2026, 11, 13, 12, 0, tzinfo=UTC)
DECIDED_AT = datetime(2026, 6, 15, 12, 0, tzinfo=UTC)
PLAYER_ID = 101
GAME_ID = 11
PRIOR_GAME_ID = 10
PRIOR_TIP = datetime(2026, 11, 10, 0, 0, tzinfo=UTC)


def seed_identity(conn: Any) -> None:
    conn.execute(
        """
        INSERT INTO teams (team_id, abbreviation, full_name)
        VALUES (1, 'BOS', 'Boston Celtics'), (2, 'NYK', 'New York Knicks')
        """
    )
    conn.execute(
        """
        INSERT INTO players (player_id, first_name, last_name, full_name, team_id)
        VALUES (101, 'Jayson', 'Tatum', 'Jayson Tatum', 1)
        """
    )
    conn.execute(
        """
        INSERT INTO model_versions (
            version, market, family, trained_through, code_sha, feature_hash,
            metrics, s3_uri, status
        ) VALUES (
            'forward-model', 'pts', 'lightgbm', DATE '2026-01-01', 'abc', 'def',
            '{"mae": 1.0}'::jsonb, 's3://models/example', 'candidate'
        )
        """
    )


def seed_game(
    conn: Any,
    game_id: int,
    tip: datetime,
    *,
    season: str = "2026-27",
    status: str = "Final",
) -> None:
    conn.execute(
        """
        INSERT INTO games (
            game_id, season, season_type, tip_utc, status,
            home_team_id, away_team_id, available_at
        ) VALUES (%s, %s, 'regular', %s, %s, 1, 2, %s)
        """,
        (game_id, season, tip, status, tip),
    )


def seed_box(
    conn: Any,
    game_id: int,
    *,
    pts: float | None,
    minutes: float = 32.0,
    available_at: datetime | None = None,
    reb: float | None = 8.0,
    ast: float | None = 4.0,
    fg3m: float | None = 2.0,
    stl: float | None = 1.0,
    blk: float | None = 1.0,
) -> None:
    tip = conn.execute(
        "SELECT tip_utc, game_date_et FROM games WHERE game_id = %s",
        (game_id,),
    ).fetchone()
    stamp = available_at or (tip["tip_utc"] + timedelta(hours=3))
    conn.execute(
        """
        INSERT INTO player_game_stats (
            game_id, player_id, game_date_et, starter, "min",
            pts, reb, ast, fg3m, stl, blk, available_at
        ) VALUES (%s, %s, %s, true, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            game_id,
            PLAYER_ID,
            tip["game_date_et"],
            minutes,
            pts,
            reb,
            ast,
            fg3m,
            stl,
            blk,
            stamp,
        ),
    )


def seed_median(
    conn: Any,
    *,
    game_id: int,
    snapshot_point: str,
    line: float,
    tip: datetime,
    available_at: datetime,
    market: str = "pts",
) -> None:
    conn.execute(
        """
        INSERT INTO odds_median (
            game_id, player_id, market, snapshot_point, tip_utc,
            line, book_count, bdl_overlap_book_count, vendors, available_at
        ) VALUES (%s, %s, %s, %s, %s, %s, 1, 1, ARRAY['DraftKings'], %s)
        """,
        (game_id, PLAYER_ID, market, snapshot_point, tip, line, available_at),
    )


def seed_prediction(
    conn: Any,
    *,
    game_id: int,
    snapshot_point: str,
    prediction: float,
    line: float | None,
    tip: datetime,
    as_of: datetime,
    market: str = "pts",
    status: str = "active",
    model_version: str | None = None,
) -> None:
    edge = None if line is None else prediction - float(line)
    version = model_version or ("forward-pra" if market == "pra" else "forward-model")
    conn.execute(
        """
        INSERT INTO prediction_snapshots (
            game_id, player_id, market, snapshot_point, tip_utc, as_of,
            model_version, prediction, line, edge, gate_open, status
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, false, %s)
        """,
        (
            game_id,
            PLAYER_ID,
            market,
            snapshot_point,
            tip,
            as_of,
            version,
            prediction,
            line,
            edge,
            status,
        ),
    )


def seed_market_gate(
    conn: Any,
    *,
    passed_pts_12h: bool = True,
    decided_at: datetime = DECIDED_AT,
) -> None:
    from db.constants import MARKETS, SNAPSHOT_POINTS

    for market in MARKETS:
        for point in SNAPSHOT_POINTS:
            passed = bool(passed_pts_12h and market == "pts" and point == "12h")
            conn.execute(
                """
                INSERT INTO market_gate (
                    market, snapshot_point, decided_at, passed, n,
                    hit_rate, ci_low, mae, naive_mae, evidence_uri
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    market,
                    point,
                    decided_at,
                    passed,
                    500 if passed else 10,
                    0.56 if passed else 0.40,
                    0.53 if passed else 0.30,
                    1.0,
                    2.0,
                    "file://gate-evidence.json",
                ),
            )


def seed_scored_pts_game(
    conn: Any,
    *,
    prediction: float = 28.0,
    line_12h: float = 27.5,
    line_1h: float = 28.5,
    actual: float = 29.0,
    prior_pts: float = 26.0,
) -> None:
    """One finished 2026-27 game with a prior box, 12h pick, and 1h close."""
    seed_identity(conn)
    seed_game(conn, PRIOR_GAME_ID, PRIOR_TIP, season="2026-27")
    seed_box(conn, PRIOR_GAME_ID, pts=prior_pts, available_at=PRIOR_TIP + timedelta(hours=3))
    seed_game(conn, GAME_ID, TIP, season="2026-27")
    seed_box(conn, GAME_ID, pts=actual)
    seed_median(
        conn,
        game_id=GAME_ID,
        snapshot_point="12h",
        line=line_12h,
        tip=TIP,
        available_at=AS_OF_12H,
    )
    seed_median(
        conn,
        game_id=GAME_ID,
        snapshot_point="1h",
        line=line_1h,
        tip=TIP,
        available_at=TIP - timedelta(hours=1),
    )
    seed_prediction(
        conn,
        game_id=GAME_ID,
        snapshot_point="12h",
        prediction=prediction,
        line=line_12h,
        tip=TIP,
        as_of=AS_OF_12H,
    )
