"""Synthetic multi-season slates for Postgres model tests.

The regression slate is stationary on purpose. Seasons ``2022-23`` and
``2023-24`` score 20 plus a fixed residual. Season ``2024-25`` scores 20.
Season ``2025-26`` scores 5. Every prop line is 19.5. A deep tree can
memorize the residual from features that do not repeat later. A one-tree
model can only predict a coarse mean.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from db.constants import MARKETS

NOISE = (6.0, -6.0, 4.0, -4.0, 8.0, -8.0, 3.0, -3.0, 5.0, -5.0, 7.0, -7.0)
LINE = Decimal("19.5")


def _tip(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, 23, 0, tzinfo=UTC)


def _teams(conn: object) -> None:
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO teams (team_id, abbreviation, full_name)
        VALUES (10, 'HOM', 'Home Team'), (20, 'OPP', 'Opp Team')
        ON CONFLICT (team_id) DO NOTHING
        """
    )


def _player(conn: object, player_id: int, first: str) -> None:
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO players (player_id, first_name, last_name, full_name, team_id)
        VALUES (%s, %s, 'Player', %s, 10)
        ON CONFLICT (player_id) DO NOTHING
        """,
        (player_id, first, f"{first} Player"),
    )


def _game(conn: object, game_id: int, season: str, tip: datetime, *, home: int = 10) -> date:
    away = 20 if home == 10 else 10
    row = conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO games (
            game_id, season, season_type, tip_utc, status,
            home_team_id, away_team_id, available_at
        ) VALUES (%s, %s, 'regular', %s, 'Final', %s, %s, %s)
        RETURNING game_date_et
        """,
        (game_id, season, tip, home, away, tip - timedelta(days=2)),
    ).fetchone()
    return row["game_date_et"]


def _stat(
    conn: object,
    game_id: int,
    player_id: int,
    game_date: date,
    tip: datetime,
    *,
    minutes: float,
    pts: float | None,
    reb: float | None = 0,
    ast: float | None = 0,
    fg3m: float | None = 0,
    stl: float | None = 0,
    blk: float | None = 0,
) -> None:
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO player_game_stats (
            game_id, player_id, game_date_et, starter, "min",
            pts, reb, ast, fg3m, stl, blk, available_at, team_id
        ) VALUES (
            %s, %s, %s, true, %s,
            %s, %s, %s, %s, %s, %s, %s,
            (SELECT team_id FROM players WHERE player_id = %s)
        )
        """,
        (game_id, player_id, game_date, minutes, pts, reb, ast, fg3m, stl, blk, tip, player_id),
    )


def _odds(
    conn: object,
    game_id: int,
    player_id: int,
    market: str,
    tip: datetime,
    line: Decimal,
    *,
    available_at: datetime | None = None,
    snapshot_point: str = "12h",
) -> None:
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO odds_median (
            game_id, player_id, market, snapshot_point, tip_utc, line,
            book_count, bdl_overlap_book_count, vendors, available_at
        ) VALUES (%s, %s, %s, %s, %s, %s, 2, 2, %s, %s)
        """,
        (
            game_id,
            player_id,
            market,
            snapshot_point,
            tip,
            line,
            ["book_a", "book_b"],
            tip - timedelta(hours=12) if available_at is None else available_at,
        ),
    )


def seed_regression_slate(conn: object) -> None:
    """Insert 12 games in each of four seasons for player 101, points only."""
    _teams(conn)
    _player(conn, 101, "Star")
    seasons = (
        ("2022-23", date(2022, 11, 1), "noise"),
        ("2023-24", date(2023, 11, 1), "noise"),
        ("2024-25", date(2024, 11, 1), "clean"),
        ("2025-26", date(2025, 11, 1), "holdout"),
    )
    game_id = 1000
    for season, start, kind in seasons:
        for index in range(12):
            tip = _tip(start + timedelta(days=3 * index))
            home = 10 if index % 2 == 0 else 20
            game_date = _game(conn, game_id, season, tip, home=home)
            if kind == "noise":
                pts = 20.0 + NOISE[index]
            elif kind == "clean":
                pts = 20.0
            else:
                pts = 5.0
            _stat(conn, game_id, 101, game_date, tip, minutes=30, pts=pts)
            _odds(conn, game_id, 101, "pts", tip, LINE)
            game_id += 1


def seed_market_cases(conn: object) -> None:
    """Insert a short slate that covers skips, combos, and a later season.

    Player 101 has a full box. Player 102 played zero minutes. Player 103 has
    a null points column. Game 2 is a later season. Game 3 stamps the median
    at tip, which is not strictly before tip. Game 4 has a median and no box.
    """
    _teams(conn)
    _player(conn, 101, "Star")
    _player(conn, 102, "Zero")
    _player(conn, 103, "Null")
    _player(conn, 104, "Later")
    tip_1 = _tip(date(2023, 11, 2))
    date_1 = _game(conn, 1, "2023-24", tip_1)
    _stat(conn, 1, 101, date_1, tip_1, minutes=30, pts=10, reb=4, ast=2, fg3m=1, stl=1, blk=0)
    _stat(conn, 1, 102, date_1, tip_1, minutes=0, pts=9, reb=1, ast=1, fg3m=1, stl=1, blk=1)
    _stat(
        conn,
        1,
        103,
        date_1,
        tip_1,
        minutes=20,
        pts=None,
        reb=3,
        ast=1,
        fg3m=2,
        stl=1,
        blk=0,
    )
    for player_id in (101, 102, 103):
        for market in MARKETS:
            _odds(conn, 1, player_id, market, tip_1, Decimal("8.5"))

    tip_2 = _tip(date(2024, 11, 2))
    date_2 = _game(conn, 2, "2024-25", tip_2)
    _stat(conn, 2, 101, date_2, tip_2, minutes=28, pts=30, reb=5, ast=5, fg3m=2, stl=1, blk=1)
    _odds(conn, 2, 101, "pts", tip_2, Decimal("12.5"))

    tip_3 = _tip(date(2024, 11, 6))
    date_3 = _game(conn, 3, "2024-25", tip_3)
    _stat(conn, 3, 101, date_3, tip_3, minutes=22, pts=11)
    _odds(conn, 3, 101, "pts", tip_3, Decimal("9.5"), available_at=tip_3)

    tip_4 = _tip(date(2024, 11, 10))
    _game(conn, 4, "2024-25", tip_4)
    _odds(conn, 4, 101, "pts", tip_4, Decimal("7.5"))


def shift_season(conn: object, season: str, *, pts_delta: float, line_delta: float) -> None:
    """Add a constant to one season's points and median lines."""
    conn.execute(  # type: ignore[attr-defined]
        """
        UPDATE player_game_stats AS pgs
        SET pts = pgs.pts + %(delta)s
        FROM games g
        WHERE g.game_id = pgs.game_id
          AND g.season = %(season)s
          AND pgs.pts IS NOT NULL
        """,
        {"delta": pts_delta, "season": season},
    )
    conn.execute(  # type: ignore[attr-defined]
        """
        UPDATE odds_median AS om
        SET line = om.line + %(delta)s
        FROM games g
        WHERE g.game_id = om.game_id
          AND g.season = %(season)s
        """,
        {"delta": line_delta, "season": season},
    )
