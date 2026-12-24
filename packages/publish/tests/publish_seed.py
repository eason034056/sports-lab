"""Synthetic rows for publisher tests. Names and ids are invented."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from db.constants import MARKETS, SNAPSHOT_POINTS

TIP = datetime(2026, 3, 2, 0, 30, tzinfo=UTC)
DATE_ET = "2026-03-01"
NOW = datetime(2026, 3, 1, 20, 0, tzinfo=UTC)
VISIBLE = datetime(2026, 2, 1, 0, 0, tzinfo=UTC)
HOURS = {"12h": 12, "6h": 6, "3h": 3, "1h": 1}
GAME_ID = 100
PLAYER_ID = 10
OLD_TIP = datetime(2026, 3, 1, 0, 30, tzinfo=UTC)


def as_of(tip: datetime, point: str) -> datetime:
    return tip - timedelta(hours=HOURS[point])


def seed_models(conn: object) -> None:
    for market in MARKETS:
        conn.execute(  # type: ignore[attr-defined]
            """
            INSERT INTO model_versions (
                version, market, family, trained_through, code_sha,
                feature_hash, metrics, s3_uri, status
            ) VALUES (
                %(version)s, %(market)s, 'lightgbm', '2026-01-01', 'spo194',
                'hash', '{}'::jsonb, 's3://synthetic/model', 'live'
            )
            ON CONFLICT (version) DO NOTHING
            """,
            {"version": f"{market}-v1", "market": market},
        )


def seed_club(conn: object) -> None:
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO teams (team_id, abbreviation, full_name)
        VALUES (1, 'NYK', 'Knicks'), (2, 'BOS', 'Celtics')
        ON CONFLICT (team_id) DO NOTHING
        """
    )
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO players (player_id, first_name, last_name, full_name, position, team_id)
        VALUES (10, 'Casey', 'North', 'Casey North', 'G', 1)
        ON CONFLICT (player_id) DO NOTHING
        """
    )


def seed_game(
    conn: object,
    game_id: int,
    tip: datetime,
    *,
    status: str = "scheduled",
    season_type: str = "regular",
) -> None:
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO games (
            game_id, season, season_type, tip_utc, status,
            home_team_id, away_team_id, available_at
        ) VALUES (
            %(game_id)s, '2025-26', %(season_type)s, %(tip)s, %(status)s,
            1, 2, %(stamp)s
        )
        """,
        {
            "game_id": game_id,
            "season_type": season_type,
            "tip": tip,
            "status": status,
            "stamp": VISIBLE,
        },
    )


def seed_box(
    conn: object,
    game_id: int,
    pts: float,
    stamp: datetime,
    *,
    minutes: float = 32,
) -> None:
    game_date = conn.execute(  # type: ignore[attr-defined]
        "SELECT game_date_et FROM games WHERE game_id = %(game_id)s",
        {"game_id": game_id},
    ).fetchone()["game_date_et"]
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO player_game_stats (
            game_id, player_id, game_date_et, starter, "min",
            pts, reb, ast, fg3m, stl, blk, available_at
        ) VALUES (
            %(game_id)s, 10, %(game_date)s, TRUE, %(minutes)s,
            %(pts)s, 4, 3, 1, 1, 0, %(stamp)s
        )
        """,
        {
            "game_id": game_id,
            "game_date": game_date,
            "minutes": minutes,
            "pts": pts,
            "stamp": stamp,
        },
    )


def insert_snapshot(
    conn: object,
    *,
    game_id: int = GAME_ID,
    player_id: int = PLAYER_ID,
    market: str,
    point: str,
    tip: datetime = TIP,
    prediction: float = 28.5,
    line: Decimal | None = Decimal("25.5"),
    gate_open: bool = False,
    status: str = "active",
) -> None:
    edge = None if line is None else float(prediction) - float(line)
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO prediction_snapshots (
            game_id, player_id, market, snapshot_point, tip_utc,
            as_of, model_version, prediction, line, edge, gate_open, status
        ) VALUES (
            %(game_id)s, %(player_id)s, %(market)s, %(point)s, %(tip)s,
            %(as_of)s, %(version)s, %(prediction)s, %(line)s, %(edge)s,
            %(gate_open)s, %(status)s
        )
        """,
        {
            "game_id": game_id,
            "player_id": player_id,
            "market": market,
            "point": point,
            "tip": tip,
            "as_of": as_of(tip, point),
            "version": f"{market}-v1",
            "prediction": prediction,
            "line": line,
            "edge": edge,
            "gate_open": gate_open,
            "status": status,
        },
    )


def seed_prior_form_games(conn: object) -> None:
    """Ten finished games before the snapshot, newest last in ids 1..10.

    Points alternate 30 and 20 so a 25.5 line yields five overs. A later
    game stamped after the 6h as_of must stay out of the form window.
    """
    for index in range(10):
        game_id = index + 1
        tip = datetime(2026, 2, 10 + index, 0, 30, tzinfo=UTC)
        seed_game(conn, game_id, tip, status="Final")
        pts = 30.0 if index % 2 == 0 else 20.0
        seed_box(conn, game_id, pts, VISIBLE)
    late_tip = datetime(2026, 3, 1, 18, 0, tzinfo=UTC)
    seed_game(conn, 50, late_tip, status="Final")
    seed_box(conn, 50, 99.0, as_of(TIP, "6h") + timedelta(minutes=5))


def insert_median(
    conn: object,
    *,
    market: str,
    point: str,
    line: Decimal,
    stamp: datetime,
    game_id: int = GAME_ID,
    player_id: int = PLAYER_ID,
    tip: datetime = TIP,
    vendor: str = "DraftKings",
) -> None:
    """Store the median that the snapshot writer copies onto the prediction."""
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO odds_median (
            game_id, player_id, market, snapshot_point, tip_utc,
            line, book_count, bdl_overlap_book_count, vendors, available_at
        ) VALUES (
            %(game_id)s, %(player_id)s, %(market)s, %(point)s, %(tip)s,
            %(line)s, 1, 1, %(vendors)s, %(stamp)s
        )
        """,
        {
            "game_id": game_id,
            "player_id": player_id,
            "market": market,
            "point": point,
            "tip": tip,
            "line": line,
            "vendors": [vendor],
            "stamp": stamp,
        },
    )


def insert_live_observation(
    conn: object,
    *,
    market: str,
    point: str,
    line: Decimal,
    stamp: datetime,
    vendor: str = "DraftKings",
    game_id: int = GAME_ID,
    player_id: int = PLAYER_ID,
    tip: datetime = TIP,
    over_odds: int | None = -110,
    under_odds: int | None = -110,
) -> None:
    """Insert one live ladder rung. Live snapshots do not write ``odds_raw``."""
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO prop_line_observations (
            game_id, player_id, market, vendor, line, tip_utc, snapshot_point,
            observed_at, over_odds, under_odds, market_type, available_at
        ) VALUES (
            %(game_id)s, %(player_id)s, %(market)s, %(vendor)s, %(line)s, %(tip)s,
            %(point)s, %(stamp)s, %(over_odds)s, %(under_odds)s, 'over_under', %(stamp)s
        )
        """,
        {
            "game_id": game_id,
            "player_id": player_id,
            "market": market,
            "vendor": vendor,
            "line": line,
            "tip": tip,
            "point": point,
            "stamp": stamp,
            "over_odds": over_odds,
            "under_odds": under_odds,
        },
    )


def insert_quote(
    conn: object,
    *,
    market: str,
    point: str,
    line: Decimal,
    stamp: datetime,
    vendor: str = "DraftKings",
    game_id: int = GAME_ID,
    player_id: int = PLAYER_ID,
    over_odds: int | None = -110,
    under_odds: int | None = -110,
) -> None:
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO odds_raw (
            game_id, player_id, market, vendor, line, observed_at,
            over_odds, under_odds, snapshot_point, market_type, available_at
        ) VALUES (
            %(game_id)s, %(player_id)s, %(market)s, %(vendor)s, %(line)s, %(stamp)s,
            %(over_odds)s, %(under_odds)s, %(point)s, 'over_under', %(stamp)s
        )
        """,
        {
            "game_id": game_id,
            "player_id": player_id,
            "market": market,
            "vendor": vendor,
            "line": line,
            "stamp": stamp,
            "point": point,
            "over_odds": over_odds,
            "under_odds": under_odds,
        },
    )


def insert_gate_row(
    conn: object,
    *,
    market: str,
    point: str,
    decided_at: datetime,
    passed: bool,
    n: int = 120,
    hit_rate: float | None = 0.55,
) -> None:
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO market_gate (market, snapshot_point, decided_at, passed, n, hit_rate)
        VALUES (%(market)s, %(point)s, %(decided_at)s, %(passed)s, %(n)s, %(hit_rate)s)
        """,
        {
            "market": market,
            "point": point,
            "decided_at": decided_at,
            "passed": passed,
            "n": n,
            "hit_rate": hit_rate,
        },
    )


def seed_gate(conn: object, *, decided_at: datetime, passed: set[tuple[str, str]]) -> None:
    """Store one decision for all 40 cells. Cells outside ``passed`` failed."""
    for market in MARKETS:
        for point in SNAPSHOT_POINTS:
            insert_gate_row(
                conn,
                market=market,
                point=point,
                decided_at=decided_at,
                passed=(market, point) in passed,
            )


def seed_active_slate(conn: object, *, include_null_line: bool = True) -> None:
    """One game, one player, all 40 market/point rows, plus one superseded tip."""
    seed_models(conn)
    seed_club(conn)
    seed_prior_form_games(conn)
    seed_game(conn, GAME_ID, TIP)
    for market in MARKETS:
        for point in SNAPSHOT_POINTS:
            line: Decimal | None = Decimal("25.5")
            if include_null_line and market == "fg3m":
                line = None
            insert_snapshot(conn, market=market, point=point, line=line, gate_open=False)
            insert_snapshot(
                conn,
                market=market,
                point=point,
                tip=OLD_TIP,
                prediction=11.0,
                line=Decimal("10.5"),
                status="superseded",
            )
