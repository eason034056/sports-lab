"""Point-in-time feature tests.

The slate below is the multi-game history used by the hand checks.
Star is player 101 on team 10. Mate is 102. Opponent players are 201 and
202 on team 20. Team 30 and team 40 supply the points those opponents allowed.

Star's played games, in tip order, with minutes and the six box columns:

    game 1  min 20  pts 10  reb 4  ast 2  fg3m 1  stl 1  blk 0  starter
    game 2  min 30  pts 20  reb 8  ast 4  fg3m 2  stl 2  blk 2  starter
    game 3  min 40  pts 30  reb 12 ast 6  fg3m 3  stl 3  blk 4  bench

Mate on the same three games:

    game 1  min 12  pts 2  reb 2  ast 2  fg3m 0  stl 0  blk 0  bench
    game 2  min 18  pts 4  reb 4  ast 4  fg3m 1  stl 1  blk 1  starter
    game 3  min 24  pts 6  reb 6  ast 6  fg3m 2  stl 2  blk 2  starter

Game 3 and the 3h odds are stamped exactly at ``AS_OF``. A strict ``<``
would drop them. The injury report is stamped one hour earlier.
"""

from __future__ import annotations

import math
import struct
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from db.constants import MARKETS, SNAPSHOT_POINTS
from features import (
    FEATURE_NAMES,
    MARKET_COMPONENTS,
    FeatureRow,
    assert_line_free,
    build_features,
)

AS_OF = datetime(2026, 1, 15, 18, 0, tzinfo=UTC)
REPORT_AT = datetime(2026, 1, 15, 17, 0, tzinfo=UTC)
EARLY = datetime(2026, 1, 15, 16, 59, tzinfo=UTC)
TARGET_TIP = datetime(2026, 1, 16, 0, 0, tzinfo=UTC)
SIX_H_AT = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)
FUTURE = datetime(2026, 1, 15, 19, 0, tzinfo=UTC)
NY = ZoneInfo("America/New_York")

TIP_1 = datetime(2026, 1, 3, 0, 30, tzinfo=UTC)
TIP_2 = datetime(2026, 1, 6, 0, 30, tzinfo=UTC)
TIP_3 = datetime(2026, 1, 14, 0, 30, tzinfo=UTC)
TIP_4 = datetime(2026, 1, 4, 0, 30, tzinfo=UTC)
TIP_5 = datetime(2026, 1, 8, 0, 30, tzinfo=UTC)

LINES = {
    "pts": Decimal("25.5"),
    "reb": Decimal("8.5"),
    "ast": Decimal("4.5"),
    "fg3m": Decimal("2.5"),
    "stl": Decimal("1.5"),
    "blk": Decimal("1.5"),
    "pr": Decimal("33.5"),
    "pa": Decimal("29.5"),
    "ra": Decimal("16.5"),
    "pra": Decimal("39.5"),
}

# (mean of the three-game series, sample standard deviation)
TARGET = {
    "pts": (20.0, 10.0),
    "reb": (8.0, 4.0),
    "ast": (4.0, 2.0),
    "fg3m": (2.0, 1.0),
    "stl": (2.0, 1.0),
    "blk": (2.0, 2.0),
    "pr": (28.0, 14.0),
    "pa": (24.0, 12.0),
    "ra": (12.0, 6.0),
    "pra": (32.0, 16.0),
}
SERIES = {
    "pts": [10.0, 20.0, 30.0],
    "reb": [4.0, 8.0, 12.0],
    "ast": [2.0, 4.0, 6.0],
    "fg3m": [1.0, 2.0, 3.0],
    "stl": [1.0, 2.0, 3.0],
    "blk": [0.0, 2.0, 4.0],
    "pr": [14.0, 28.0, 42.0],
    "pa": [12.0, 24.0, 36.0],
    "ra": [6.0, 12.0, 18.0],
    "pra": [16.0, 32.0, 48.0],
}
TEAM_TARGET = {
    "pts": 24.0,
    "reb": 12.0,
    "ast": 8.0,
    "fg3m": 3.0,
    "stl": 3.0,
    "blk": 3.0,
    "pr": 36.0,
    "pa": 32.0,
    "ra": 20.0,
    "pra": 44.0,
}
BANNED = ("line", "odds", "price", "vig", "book", "vendor", "edge", "implied")


def _hand_ewma(values: list[float], span: int) -> float:
    """Span EWMA. The level starts at the first game. alpha = 2 / (span + 1)."""
    alpha = 2.0 / (span + 1.0)
    level = values[0]
    for value in values[1:]:
        level = alpha * value + (1.0 - alpha) * level
    return level


def _hand_std(values: list[float]) -> float:
    """Sample standard deviation. Fewer than two values is 0."""
    if len(values) < 2:
        return 0.0
    mean = sum(values) / len(values)
    var = sum((value - mean) ** 2 for value in values) / (len(values) - 1)
    return math.sqrt(var)


def _team(conn: object, team_id: int, abbr: str, name: str) -> None:
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO teams (team_id, abbreviation, full_name)
        VALUES (%(team_id)s, %(abbr)s, %(name)s)
        ON CONFLICT (team_id) DO NOTHING
        """,
        {"team_id": team_id, "abbr": abbr, "name": name},
    )


def _player(conn: object, player_id: int, team_id: int, first: str, last: str) -> None:
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO players (player_id, first_name, last_name, full_name, team_id)
        VALUES (%(player_id)s, %(first)s, %(last)s, %(full)s, %(team_id)s)
        ON CONFLICT (player_id) DO NOTHING
        """,
        {
            "player_id": player_id,
            "first": first,
            "last": last,
            "full": f"{first} {last}",
            "team_id": team_id,
        },
    )


def _game(
    conn: object,
    game_id: int,
    tip: datetime,
    home: int,
    away: int,
    available_at: datetime,
    *,
    season: str = "2025-26",
) -> None:
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO games (
            game_id, season, season_type, tip_utc, status,
            home_team_id, away_team_id, available_at
        ) VALUES (
            %(game_id)s, %(season)s, 'regular', %(tip)s, 'Final',
            %(home)s, %(away)s, %(available_at)s
        )
        """,
        {
            "game_id": game_id,
            "season": season,
            "tip": tip,
            "home": home,
            "away": away,
            "available_at": available_at,
        },
    )


def _stat(
    conn: object,
    game_id: int,
    player_id: int,
    minutes: float,
    available_at: datetime,
    *,
    starter: bool | None = True,
    pts: float | None = 0,
    reb: float | None = 0,
    ast: float | None = 0,
    fg3m: float | None = 0,
    stl: float | None = 0,
    blk: float | None = 0,
) -> None:
    game_date = conn.execute(  # type: ignore[attr-defined]
        "SELECT game_date_et FROM games WHERE game_id = %(game_id)s",
        {"game_id": game_id},
    ).fetchone()["game_date_et"]
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO player_game_stats (
            game_id, player_id, game_date_et, starter, "min",
            pts, reb, ast, fg3m, stl, blk, available_at, team_id
        ) VALUES (
            %(game_id)s, %(player_id)s, %(game_date_et)s, %(starter)s, %(minutes)s,
            %(pts)s, %(reb)s, %(ast)s, %(fg3m)s, %(stl)s, %(blk)s, %(available_at)s,
            (SELECT team_id FROM players WHERE player_id = %(player_id)s)
        )
        """,
        {
            "game_id": game_id,
            "player_id": player_id,
            "game_date_et": game_date,
            "starter": starter,
            "minutes": minutes,
            "pts": pts,
            "reb": reb,
            "ast": ast,
            "fg3m": fg3m,
            "stl": stl,
            "blk": blk,
            "available_at": available_at,
        },
    )


def _report(
    conn: object,
    url: str,
    published: datetime,
    status: str,
    rows: list[dict[str, object]],
) -> int:
    report_id = conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO injury_reports (url, published_at_et, sha256, s3_key, parse_status)
        VALUES (%(url)s, %(published)s, %(sha)s, %(key)s, %(status)s)
        RETURNING report_id
        """,
        {
            "url": url,
            "published": published,
            "sha": "ab" * 32,
            "key": f"reports/{url}",
            "status": status,
        },
    ).fetchone()["report_id"]
    for row in rows:
        conn.execute(  # type: ignore[attr-defined]
            """
            INSERT INTO injury_report_rows (
                report_id, team_id, player_raw, player_id, status, reason, match_method
            ) VALUES (
                %(report_id)s, %(team_id)s, %(player_raw)s, %(player_id)s,
                %(status)s, %(reason)s, 'exact'
            )
            """,
            {"report_id": report_id, "reason": "ankle", **row},
        )
    return int(report_id)


def _odds(
    conn: object,
    game_id: int,
    player_id: int,
    market: str,
    tip: datetime,
    snapshot: str,
    line: Decimal,
    available_at: datetime,
    *,
    book_count: int = 4,
) -> None:
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO odds_median (
            game_id, player_id, market, snapshot_point, tip_utc, line,
            book_count, bdl_overlap_book_count, vendors, available_at
        ) VALUES (
            %(game_id)s, %(player_id)s, %(market)s, %(snapshot)s, %(tip)s, %(line)s,
            %(book_count)s, 2, %(vendors)s, %(available_at)s
        )
        """,
        {
            "game_id": game_id,
            "player_id": player_id,
            "market": market,
            "snapshot": snapshot,
            "tip": tip,
            "line": line,
            "book_count": book_count,
            "vendors": ["book_a", "book_b"],
            "available_at": available_at,
        },
    )


def _roster(conn: object) -> None:
    _team(conn, 10, "HOM", "Home Team")
    _team(conn, 20, "OPP", "Opp Team")
    _team(conn, 30, "THR", "Third Team")
    _team(conn, 40, "FAR", "Far Team")
    _player(conn, 101, 10, "Star", "Player")
    _player(conn, 102, 10, "Mate", "Player")
    _player(conn, 201, 20, "Opp", "One")
    _player(conn, 202, 20, "Opp", "Two")
    _player(conn, 301, 30, "Third", "One")
    _player(conn, 401, 40, "Far", "One")


def _history(conn: object) -> None:
    """Insert the slate documented at the top of this module."""
    _roster(conn)
    past = (
        (1, TIP_1, 10, 30, TIP_1 + timedelta(hours=4)),
        (2, TIP_2, 40, 10, TIP_2 + timedelta(hours=4)),
        (3, TIP_3, 20, 10, AS_OF),
        (4, TIP_4, 20, 30, TIP_4 + timedelta(hours=4)),
        (5, TIP_5, 40, 20, TIP_5 + timedelta(hours=4)),
    )
    for game_id, tip, home, away, stamp in past:
        _game(conn, game_id, tip, home, away, stamp)
    _game(conn, 900, TARGET_TIP, 10, 20, datetime(2026, 1, 1, tzinfo=UTC))

    star = (
        (1, TIP_1 + timedelta(hours=4), 20, 10, 4, 2, 1, 1, 0, True),
        (2, TIP_2 + timedelta(hours=4), 30, 20, 8, 4, 2, 2, 2, True),
        (3, AS_OF, 40, 30, 12, 6, 3, 3, 4, False),
    )
    for game_id, stamp, minutes, pts, reb, ast, fg3m, stl, blk, starter in star:
        _stat(
            conn,
            game_id,
            101,
            minutes,
            stamp,
            starter=starter,
            pts=pts,
            reb=reb,
            ast=ast,
            fg3m=fg3m,
            stl=stl,
            blk=blk,
        )
    mate = (
        (1, TIP_1 + timedelta(hours=4), 12, 2, 2, 2, 0, 0, 0, False),
        (2, TIP_2 + timedelta(hours=4), 18, 4, 4, 4, 1, 1, 1, True),
        (3, AS_OF, 24, 6, 6, 6, 2, 2, 2, True),
    )
    for game_id, stamp, minutes, pts, reb, ast, fg3m, stl, blk, starter in mate:
        _stat(
            conn,
            game_id,
            102,
            minutes,
            stamp,
            starter=starter,
            pts=pts,
            reb=reb,
            ast=ast,
            fg3m=fg3m,
            stl=stl,
            blk=blk,
        )
    for game_id, stamp in (
        (4, TIP_4 + timedelta(hours=4)),
        (5, TIP_5 + timedelta(hours=4)),
        (3, AS_OF),
    ):
        _stat(
            conn,
            game_id,
            201,
            20,
            stamp,
            starter=True,
            pts=8,
            reb=2,
            ast=2,
            fg3m=1,
            stl=1,
            blk=1,
        )
        _stat(
            conn,
            game_id,
            202,
            10,
            stamp,
            starter=False,
            pts=4,
            reb=1,
            ast=1,
            fg3m=0,
            stl=0,
            blk=0,
        )
    _stat(
        conn,
        4,
        301,
        20,
        TIP_4 + timedelta(hours=4),
        pts=10,
        reb=4,
        ast=6,
        fg3m=1,
        stl=1,
        blk=1,
    )
    _stat(
        conn,
        5,
        401,
        22,
        TIP_5 + timedelta(hours=4),
        pts=20,
        reb=8,
        ast=4,
        fg3m=2,
        stl=2,
        blk=2,
    )
    _report(
        conn,
        "https://reports.example/early",
        REPORT_AT,
        "ok",
        [
            {
                "team_id": 10,
                "player_raw": "Star Player",
                "player_id": 101,
                "status": "Questionable",
            },
            {"team_id": 10, "player_raw": "Mate Player", "player_id": 102, "status": "Out"},
            {"team_id": 10, "player_raw": "Nameless Wing", "player_id": None, "status": "Out"},
            {"team_id": 20, "player_raw": "Opp One", "player_id": 201, "status": "Out"},
        ],
    )
    for market, line in LINES.items():
        _odds(conn, 900, 101, market, TARGET_TIP, "6h", line - Decimal("1"), SIX_H_AT, book_count=3)
        _odds(conn, 900, 101, market, TARGET_TIP, "3h", line, AS_OF, book_count=4)


def _upcoming(
    conn: object,
    *,
    game_id: int = 900,
    player_id: int = 101,
    team_id: int = 10,
    opp_id: int = 20,
    tip: datetime | None = None,
    season: str = "2025-26",
    home: int | None = None,
    away: int | None = None,
) -> datetime:
    """Insert one upcoming game and a pts 3h line. Return the tip."""
    tip = TARGET_TIP if tip is None else tip
    _team(conn, team_id, f"T{team_id}", f"Team {team_id}")
    _team(conn, opp_id, f"O{opp_id}", f"Opp {opp_id}")
    _player(conn, player_id, team_id, "Star", "Player")
    _game(
        conn,
        game_id,
        tip,
        team_id if home is None else home,
        opp_id if away is None else away,
        datetime(2026, 1, 1, tzinfo=UTC),
        season=season,
    )
    # Stamp the line on New Year's Day so later as_of values in January,
    # March, July, and November all see it. Callers that need a closer
    # stamp delete this row and insert their own.
    _odds(
        conn,
        game_id,
        player_id,
        "pts",
        tip,
        "3h",
        Decimal("10.5"),
        datetime(2026, 1, 1, tzinfo=UTC),
    )
    return tip


def _keys(rows: tuple[FeatureRow, ...]) -> tuple[tuple[object, ...], ...]:
    return tuple(
        (row.tip_utc, row.game_id, row.player_id, row.market, row.snapshot_point) for row in rows
    )


def _assert_same_bytes(left: tuple[FeatureRow, ...], right: tuple[FeatureRow, ...]) -> None:
    assert _keys(left) == _keys(right)
    assert len(left) == len(right)
    for before, after in zip(left, right, strict=True):
        assert before.line == after.line
        assert before.book_count == after.book_count
        assert before.odds_available_at == after.odds_available_at
        for name in FEATURE_NAMES:
            first = before.features[name]
            second = after.features[name]
            assert struct.pack("!d", first) == struct.pack("!d", second), name


def _finite(row: FeatureRow) -> None:
    assert tuple(row.features) == FEATURE_NAMES
    for name in FEATURE_NAMES:
        value = row.features[name]
        assert type(value) is float, name
        assert math.isfinite(value), name


def test_feature_names_cover_every_market_and_stay_line_free() -> None:
    assert len(FEATURE_NAMES) == len(set(FEATURE_NAMES))
    assert set(MARKET_COMPONENTS) == set(MARKETS)
    assert MARKET_COMPONENTS["pr"] == ("pts", "reb")
    assert MARKET_COMPONENTS["pa"] == ("pts", "ast")
    assert MARKET_COMPONENTS["ra"] == ("reb", "ast")
    assert MARKET_COMPONENTS["pra"] == ("pts", "reb", "ast")
    assert_line_free(FEATURE_NAMES)
    for name in FEATURE_NAMES:
        folded = name.casefold()
        assert not any(token in folded for token in BANNED)
    for bad in (
        "player_line",
        "implied_total",
        "book_count",
        "closing_odds",
        "vig_free",
        "vendor_id",
        "edge_pts",
        "price_american",
    ):
        try:
            assert_line_free((bad,))
        except ValueError:
            continue
        raise AssertionError(bad)


def test_naive_as_of_raises(conn: object) -> None:
    try:
        build_features(conn, datetime(2026, 1, 15, 18, 0))
    except ValueError as exc:
        assert "timezone-aware" in str(exc)
    else:
        raise AssertionError("naive as_of was accepted")
    try:
        build_features(conn, AS_OF, snapshot_point="2h")
    except ValueError as exc:
        assert "2h" in str(exc)
    else:
        raise AssertionError("unknown snapshot was accepted")
    try:
        build_features(conn, AS_OF, markets=("points",))
    except ValueError as exc:
        assert "points" in str(exc)
    else:
        raise AssertionError("unknown market was accepted")


def test_future_rows_do_not_change_features(conn: object) -> None:
    _history(conn)
    before = build_features(conn, AS_OF)
    assert len(before) == len(MARKETS)

    _player(conn, 103, 10, "Extra", "Mate")
    _player(conn, 109, 10, "Late", "Stat")
    # Game row stamped after as_of, box score stamped before it.
    _game(conn, 800, datetime(2026, 1, 12, 0, 30, tzinfo=UTC), 10, 30, FUTURE)
    _stat(conn, 800, 109, 20, AS_OF - timedelta(hours=1), pts=50, reb=10, ast=10)
    # Upcoming game the schedule did not know about yet, with an early line.
    later_tip = datetime(2026, 1, 16, 2, 0, tzinfo=UTC)
    _game(conn, 801, later_tip, 10, 20, FUTURE)
    _odds(conn, 801, 101, "pts", later_tip, "3h", Decimal("50.5"), SIX_H_AT)
    # Past game whose box score shows up after as_of.
    _game(
        conn,
        802,
        datetime(2026, 1, 10, 0, 30, tzinfo=UTC),
        10,
        20,
        datetime(2026, 1, 10, tzinfo=UTC),
    )
    _stat(conn, 802, 101, 15, FUTURE, pts=80, reb=20, ast=20)
    # Game that tips after as_of and before the target, box score still in the future.
    _game(
        conn,
        803,
        datetime(2026, 1, 15, 21, 0, tzinfo=UTC),
        10,
        40,
        datetime(2026, 1, 1, tzinfo=UTC),
    )
    _stat(conn, 803, 102, 20, FUTURE, pts=40, reb=10, ast=10)
    # A stat on a game that was already visible, stamped after as_of.
    _stat(conn, 1, 109, 18, FUTURE, pts=50, reb=10, ast=10)
    future_report = _report(
        conn,
        "https://reports.example/later",
        FUTURE,
        "ok",
        [
            {"team_id": 10, "player_raw": "Star Player", "player_id": 101, "status": "Out"},
            {"team_id": 10, "player_raw": "Extra Mate", "player_id": 103, "status": "Out"},
        ],
    )
    assert future_report > 0
    for market in MARKETS:
        _odds(
            conn,
            900,
            101,
            market,
            TARGET_TIP,
            "1h",
            Decimal("99.5"),
            FUTURE,
            book_count=5,
        )
    _odds(conn, 900, 102, "pts", TARGET_TIP, "1h", Decimal("12.5"), FUTURE)

    after = build_features(conn, AS_OF)
    _assert_same_bytes(before, after)


def test_historical_as_of_matches_hand_calculation(conn: object) -> None:
    _history(conn)
    rows = build_features(conn, AS_OF)
    assert type(rows) is tuple
    assert [row.market for row in rows] == [
        "ast",
        "blk",
        "fg3m",
        "pa",
        "pr",
        "pra",
        "pts",
        "ra",
        "reb",
        "stl",
    ]
    assert {row.market for row in rows} == set(MARKETS)
    assert _hand_ewma(SERIES["pts"], 5) == 18.888888888888893
    assert _hand_std(SERIES["pts"]) == 10.0

    for row in rows:
        _finite(row)
        assert row.game_id == 900
        assert row.player_id == 101
        assert row.team_id == 10
        assert row.opponent_team_id == 20
        assert row.snapshot_point == "3h"
        assert row.tip_utc == TARGET_TIP
        assert row.as_of == AS_OF
        assert row.line == LINES[row.market]
        assert row.book_count == 4
        assert row.odds_available_at == AS_OF
        assert "line" not in row.features
        assert "book_count" not in row.features
        mean, std = TARGET[row.market]
        assert row.features["player_target_mean_5"] == mean
        assert row.features["player_target_mean_10"] == mean
        assert row.features["player_target_mean_season"] == mean
        assert row.features["player_target_std_10"] == std
        assert row.features["player_target_ewma_5"] == _hand_ewma(SERIES[row.market], 5)
        assert row.features["player_target_ewma_10"] == _hand_ewma(SERIES[row.market], 10)
        assert row.features["player_min_mean_5"] == 30.0
        assert row.features["player_min_mean_10"] == 30.0
        assert row.features["player_min_ewma_5"] == _hand_ewma([20.0, 30.0, 40.0], 5)
        assert row.features["player_pts_mean_5"] == 20.0
        assert row.features["player_reb_mean_5"] == 8.0
        assert row.features["player_ast_mean_5"] == 4.0
        assert row.features["player_fg3m_mean_5"] == 2.0
        assert row.features["player_stl_mean_5"] == 2.0
        assert row.features["player_blk_mean_5"] == 2.0
        assert row.features["player_games_played"] == 3.0
        assert row.features["player_starter_rate_5"] == 2.0 / 3.0
        assert row.features["player_starter_rate_10"] == 2.0 / 3.0
        assert row.features["is_home"] == 1.0
        assert row.features["rest_days"] == 2.0
        assert row.features["is_b2b"] == 0.0
        assert row.features["team_pts_mean_5"] == 24.0
        assert row.features["team_pts_ewma_5"] == _hand_ewma([12.0, 24.0, 36.0], 5)
        assert row.features["team_target_stat_mean_5"] == TEAM_TARGET[row.market]
        assert row.features["team_games_played"] == 3.0
        assert row.features["opp_pts_allowed_mean_5"] == 22.0
        assert row.features["opp_pts_allowed_ewma_5"] == _hand_ewma([10.0, 20.0, 36.0], 5)
        assert row.features["opp_games_played"] == 3.0
        assert row.features["injury_report_available"] == 1.0
        assert row.features["player_injury_out"] == 0.0
        assert row.features["player_injury_doubtful"] == 0.0
        assert row.features["player_injury_questionable"] == 1.0
        assert row.features["player_injury_probable"] == 0.0
        assert row.features["team_teammates_out"] == 2.0
        assert row.features["team_teammates_doubtful"] == 0.0
        assert row.features["team_teammates_questionable"] == 0.0
        assert row.features["team_missing_min_out"] == 18.0
        assert row.features["opp_players_out"] == 1.0
        with_struct = struct.pack("!d", row.features["player_target_mean_5"])
        assert with_struct == struct.pack("!d", mean)

    pts = rows[6]
    assert pts.market == "pts"
    reb = next(row for row in rows if row.market == "reb")
    assert pts.features["player_min_mean_5"] == reb.features["player_min_mean_5"]
    assert pts.features["player_target_mean_5"] != reb.features["player_target_mean_5"]
    # Opponent allowed series is team 30, team 40, then team 10's game-3 total.
    assert reb.features["opp_target_stat_allowed_mean_5"] == 10.0
    assert pts.features["opp_target_stat_allowed_mean_5"] == 22.0
    ast = next(row for row in rows if row.market == "ast")
    assert ast.features["opp_target_stat_allowed_mean_5"] == (6.0 + 4.0 + 12.0) / 3.0


def test_boundary_instants_include_rows_stamped_at_as_of(conn: object) -> None:
    _history(conn)
    early = build_features(conn, EARLY)
    exact_report = build_features(conn, REPORT_AT)
    assert len(early) == len(MARKETS)
    assert len(exact_report) == len(MARKETS)
    pts_early = next(row for row in early if row.market == "pts")
    pts_report = next(row for row in exact_report if row.market == "pts")
    assert pts_early.features["player_target_mean_5"] == 15.0
    assert pts_early.features["player_target_std_10"] == _hand_std([10.0, 20.0])
    assert pts_early.features["player_games_played"] == 2.0
    assert pts_early.features["player_starter_rate_5"] == 1.0
    assert pts_early.features["player_min_mean_5"] == 25.0
    assert pts_early.features["rest_days"] == 10.0
    assert pts_early.features["is_b2b"] == 0.0
    assert pts_early.features["team_pts_mean_5"] == 18.0
    assert pts_early.features["team_games_played"] == 2.0
    assert pts_early.features["opp_pts_allowed_mean_5"] == 15.0
    assert pts_early.features["opp_games_played"] == 2.0
    assert pts_early.features["injury_report_available"] == 0.0
    assert pts_early.features["player_injury_questionable"] == 0.0
    assert pts_early.features["team_teammates_out"] == 0.0
    assert pts_early.features["team_missing_min_out"] == 0.0
    assert pts_early.snapshot_point == "6h"
    assert pts_report.snapshot_point == "6h"
    assert pts_early.book_count == 3
    assert pts_early.line == LINES["pts"] - Decimal("1")
    assert pts_report.features["player_target_mean_5"] == pts_early.features["player_target_mean_5"]
    assert pts_report.features["rest_days"] == 10.0
    assert pts_report.features["injury_report_available"] == 1.0
    assert pts_report.features["player_injury_questionable"] == 1.0
    assert pts_report.features["team_teammates_out"] == 2.0
    assert pts_report.features["team_missing_min_out"] == 15.0
    assert pts_report.features["opp_players_out"] == 1.0
    injury_names = {
        "injury_report_available",
        "player_injury_out",
        "player_injury_doubtful",
        "player_injury_questionable",
        "player_injury_probable",
        "team_teammates_out",
        "team_teammates_doubtful",
        "team_teammates_questionable",
        "team_missing_min_out",
        "opp_players_out",
    }
    for name in FEATURE_NAMES:
        if name in injury_names:
            continue
        assert struct.pack("!d", pts_early.features[name]) == struct.pack(
            "!d", pts_report.features[name]
        ), name


def test_line_mutation_does_not_change_feature_bytes(conn: object) -> None:
    _history(conn)
    before = build_features(conn, AS_OF)
    forced = build_features(conn, AS_OF, snapshot_point="6h")
    assert [row.snapshot_point for row in forced] == ["6h"] * len(MARKETS)
    for row in forced:
        assert row.line == LINES[row.market] - Decimal("1")
        assert row.book_count == 3
    for left, right in zip(before, forced, strict=True):
        assert left.market == right.market
        assert left.line != right.line
        for name in FEATURE_NAMES:
            assert struct.pack("!d", left.features[name]) == struct.pack("!d", right.features[name])
    conn.execute("UPDATE odds_median SET line = line + 1")  # type: ignore[attr-defined]
    after = build_features(conn, AS_OF)
    assert len(after) == len(before)
    for old, new in zip(before, after, strict=True):
        assert new.line == old.line + Decimal("1")
        assert new.book_count == old.book_count
        for name in FEATURE_NAMES:
            assert struct.pack("!d", old.features[name]) == struct.pack("!d", new.features[name])
    with_raise = after[0]
    try:
        with_raise.features["is_home"] = 0.0  # type: ignore[index]
    except TypeError:
        pass
    else:
        raise AssertionError("feature map accepted a write")


def test_snapshot_point_selects_that_point(conn: object) -> None:
    _history(conn)
    only = build_features(conn, AS_OF, snapshot_point="12h")
    assert only == ()
    six = build_features(conn, AS_OF, snapshot_point="6h")
    assert {row.snapshot_point for row in six} == {"6h"}
    assert len(six) == len(MARKETS)
    one_market = build_features(conn, AS_OF, markets=("stl", "pts"))
    assert [row.market for row in one_market] == ["pts", "stl"]
    assert build_features(conn, AS_OF, markets=()) == ()


def test_latest_odds_break_ties_by_lead_then_tip(conn: object) -> None:
    tip = _upcoming(conn)
    conn.execute("DELETE FROM odds_median")  # type: ignore[attr-defined]
    same = AS_OF
    _odds(conn, 900, 101, "pts", tip, "12h", Decimal("11.5"), same, book_count=3)
    _odds(
        conn,
        900,
        101,
        "pts",
        tip + timedelta(days=1),
        "12h",
        Decimal("12.5"),
        same,
        book_count=3,
    )
    _odds(conn, 900, 101, "pts", tip, "1h", Decimal("13.5"), same, book_count=4)
    rows = build_features(conn, AS_OF)
    assert len(rows) == 1
    assert rows[0].snapshot_point == "1h"
    assert rows[0].line == Decimal("13.5")
    assert rows[0].tip_utc == tip
    conn.execute("DELETE FROM odds_median WHERE snapshot_point = '1h'")  # type: ignore[attr-defined]
    tied = build_features(conn, AS_OF)
    assert len(tied) == 1
    assert tied[0].snapshot_point == "12h"
    assert tied[0].line == Decimal("12.5")
    assert tied[0].tip_utc == tip


def test_available_at_beats_a_shorter_lead(conn: object) -> None:
    tip = _upcoming(conn)
    conn.execute("DELETE FROM odds_median")  # type: ignore[attr-defined]
    _odds(conn, 900, 101, "pts", tip, "1h", Decimal("9.5"), SIX_H_AT, book_count=3)
    _odds(conn, 900, 101, "pts", tip, "12h", Decimal("14.5"), AS_OF, book_count=4)
    rows = build_features(conn, AS_OF)
    assert rows[0].snapshot_point == "12h"
    assert rows[0].line == Decimal("14.5")
    assert rows[0].tip_utc == tip


def test_combo_null_component_is_left_out(conn: object) -> None:
    _team(conn, 10, "HOM", "Home Team")
    _team(conn, 20, "OPP", "Opp Team")
    _player(conn, 101, 10, "Star", "Player")
    _player(conn, 102, 10, "Mate", "Player")
    first = datetime(2026, 1, 5, 0, 30, tzinfo=UTC)
    second = datetime(2026, 1, 8, 0, 30, tzinfo=UTC)
    _game(conn, 1, first, 10, 20, first + timedelta(hours=2))
    _game(conn, 2, second, 10, 20, second + timedelta(hours=2))
    _game(conn, 900, TARGET_TIP, 10, 20, datetime(2026, 1, 1, tzinfo=UTC))
    _stat(conn, 1, 101, 10, first + timedelta(hours=2), pts=20, reb=None, ast=5)
    _stat(conn, 1, 102, 10, first + timedelta(hours=2), starter=False, pts=4, reb=6, ast=1)
    _stat(conn, 2, 101, 10, second + timedelta(hours=2), pts=10, reb=0, ast=5)
    _stat(conn, 2, 102, 10, second + timedelta(hours=2), pts=6, reb=4, ast=1)
    _odds(conn, 900, 101, "pts", TARGET_TIP, "3h", Decimal("12.5"), AS_OF)
    _odds(conn, 900, 101, "pr", TARGET_TIP, "3h", Decimal("18.5"), AS_OF)
    _odds(conn, 900, 101, "pa", TARGET_TIP, "3h", Decimal("16.5"), AS_OF)
    rows = {row.market: row for row in build_features(conn, AS_OF)}
    assert rows["pts"].features["player_target_mean_5"] == 15.0
    assert rows["pr"].features["player_target_mean_5"] == 10.0
    assert rows["pa"].features["player_target_mean_5"] == 20.0
    assert rows["pr"].features["team_target_stat_mean_5"] == 15.0
    assert rows["pts"].features["team_target_stat_mean_5"] == 20.0
    assert rows["pr"].features["player_games_played"] == 2.0


def test_zero_minutes_do_not_count_as_a_played_game(conn: object) -> None:
    tip = _upcoming(conn)
    played = datetime(2026, 1, 10, 0, 30, tzinfo=UTC)
    dnp = datetime(2026, 1, 15, 0, 30, tzinfo=UTC)
    _game(conn, 1, played, 10, 20, played + timedelta(hours=2))
    _game(conn, 2, dnp, 10, 20, dnp + timedelta(hours=2))
    _stat(conn, 1, 101, 30, played + timedelta(hours=2), pts=10, starter=None)
    _stat(conn, 2, 101, 0, dnp + timedelta(hours=2), pts=100, starter=True)
    row = build_features(conn, AS_OF)[0]
    assert row.features["player_target_mean_5"] == 10.0
    assert row.features["player_games_played"] == 1.0
    assert row.features["player_starter_rate_5"] == 0.0
    assert row.features["rest_days"] == 6.0
    assert row.features["is_b2b"] == 0.0
    assert row.tip_utc == tip


def test_back_to_back_and_long_rest(conn: object) -> None:
    _upcoming(conn)
    yesterday = datetime(2026, 1, 15, 0, 30, tzinfo=UTC)
    _game(conn, 1, yesterday, 10, 20, yesterday + timedelta(hours=2))
    _stat(conn, 1, 101, 20, yesterday + timedelta(hours=2), pts=12)
    row = build_features(conn, AS_OF)[0]
    assert row.features["rest_days"] == 1.0
    assert row.features["is_b2b"] == 1.0

    conn.execute("DELETE FROM player_game_stats")  # type: ignore[attr-defined]
    conn.execute("DELETE FROM games WHERE game_id = 1")  # type: ignore[attr-defined]
    old = datetime(2025, 12, 1, 0, 30, tzinfo=UTC)
    _game(conn, 1, old, 10, 20, old + timedelta(hours=2))
    _stat(conn, 1, 101, 20, old + timedelta(hours=2), pts=9)
    rested = build_features(conn, AS_OF)[0]
    assert rested.features["rest_days"] == 46.0
    assert rested.features["is_b2b"] == 0.0


def test_cold_start_features_are_finite(conn: object) -> None:
    _upcoming(conn)
    _player(conn, 102, 10, "Mate", "Player")
    _report(
        conn,
        "https://reports.example/cold",
        REPORT_AT,
        "ok",
        [
            {"team_id": 10, "player_raw": "Star Player", "player_id": 101, "status": "Out"},
            {"team_id": 10, "player_raw": "Mate Player", "player_id": 102, "status": "Out"},
        ],
    )
    row = build_features(conn, AS_OF)[0]
    _finite(row)
    assert row.features["player_games_played"] == 0.0
    assert row.features["player_target_mean_5"] == 0.0
    assert row.features["player_target_mean_season"] == 0.0
    assert row.features["player_target_ewma_5"] == 0.0
    assert row.features["player_target_std_10"] == 0.0
    assert row.features["player_min_mean_5"] == 0.0
    assert row.features["player_starter_rate_5"] == 0.0
    assert row.features["rest_days"] == 7.0
    assert row.features["is_b2b"] == 0.0
    assert row.features["is_home"] == 1.0
    assert row.features["team_pts_mean_5"] == 0.0
    assert row.features["team_games_played"] == 0.0
    assert row.features["opp_pts_allowed_mean_5"] == 0.0
    assert row.features["opp_games_played"] == 0.0
    assert row.features["injury_report_available"] == 1.0
    assert row.features["player_injury_out"] == 1.0
    assert row.features["team_teammates_out"] == 1.0
    assert row.features["team_missing_min_out"] == 0.0


def test_season_mean_uses_the_target_season(conn: object) -> None:
    _upcoming(conn, season="2025-26")
    old_tip = datetime(2025, 4, 2, 0, 30, tzinfo=UTC)
    new_tip = datetime(2026, 1, 8, 0, 30, tzinfo=UTC)
    _game(conn, 1, old_tip, 10, 20, old_tip + timedelta(hours=2), season="2024-25")
    _game(conn, 2, new_tip, 10, 20, new_tip + timedelta(hours=2), season="2025-26")
    _stat(conn, 1, 101, 20, old_tip + timedelta(hours=2), pts=100)
    _stat(conn, 2, 101, 20, new_tip + timedelta(hours=2), pts=10)
    row = build_features(conn, AS_OF)[0]
    assert row.features["player_target_mean_5"] == 55.0
    assert row.features["player_target_mean_season"] == 10.0
    assert row.features["player_games_played"] == 2.0


def test_away_player_is_not_home(conn: object) -> None:
    _upcoming(conn, home=20, away=10)
    row = build_features(conn, AS_OF)[0]
    assert row.team_id == 10
    assert row.opponent_team_id == 20
    assert row.features["is_home"] == 0.0


def test_rows_are_sorted_by_tip_game_player_market_snapshot(conn: object) -> None:
    _roster(conn)
    later = TARGET_TIP + timedelta(days=1)
    _game(conn, 900, TARGET_TIP, 10, 20, datetime(2026, 1, 1, tzinfo=UTC))
    _game(conn, 901, later, 20, 10, datetime(2026, 1, 1, tzinfo=UTC))
    for game_id, tip in ((900, TARGET_TIP), (901, later)):
        for player_id in (102, 101):
            for market in ("pts", "ast"):
                _odds(
                    conn,
                    game_id,
                    player_id,
                    market,
                    tip,
                    "6h",
                    Decimal("5.5"),
                    SIX_H_AT,
                    book_count=3,
                )
                _odds(conn, game_id, player_id, market, tip, "1h", Decimal("6.5"), AS_OF)
    rows = build_features(conn, AS_OF)
    assert _keys(rows) == tuple(sorted(_keys(rows)))
    assert [(row.game_id, row.player_id, row.market) for row in rows] == [
        (900, 101, "ast"),
        (900, 101, "pts"),
        (900, 102, "ast"),
        (900, 102, "pts"),
        (901, 101, "ast"),
        (901, 101, "pts"),
        (901, 102, "ast"),
        (901, 102, "pts"),
    ]


def test_injury_eastern_matches_utc(conn: object) -> None:
    _history(conn)
    et = datetime(2026, 1, 15, 13, 0, tzinfo=NY)
    assert et.astimezone(UTC) == AS_OF
    utc_rows = build_features(conn, AS_OF)
    et_rows = build_features(conn, et)
    _assert_same_bytes(utc_rows, et_rows)
    assert et_rows[0].as_of == AS_OF
    early_et = datetime(2026, 1, 15, 11, 59, tzinfo=NY)
    assert early_et.astimezone(UTC) == EARLY
    early_rows = build_features(conn, early_et)
    assert early_rows[0].features["injury_report_available"] == 0.0
    assert et_rows[0].features["injury_report_available"] == 1.0


def test_injury_july_dst_offset(conn: object) -> None:
    tip = datetime(2026, 7, 15, 23, 0, tzinfo=UTC)
    _upcoming(conn, tip=tip)
    published = datetime(2026, 7, 15, 16, 0, tzinfo=UTC)
    _report(
        conn,
        "https://reports.example/july",
        published,
        "ok",
        [{"team_id": 10, "player_raw": "Star Player", "player_id": 101, "status": "Out"}],
    )
    noon_edt = datetime(2026, 7, 15, 12, 0, tzinfo=NY)
    assert noon_edt.astimezone(UTC) == published
    included = build_features(conn, noon_edt)[0]
    excluded = build_features(conn, datetime(2026, 7, 15, 12, 0, tzinfo=UTC))[0]
    assert included.features["injury_report_available"] == 1.0
    assert included.features["player_injury_out"] == 1.0
    assert excluded.features["injury_report_available"] == 0.0
    assert excluded.features["player_injury_out"] == 0.0


def test_injury_november_fold(conn: object) -> None:
    tip = datetime(2026, 11, 1, 23, 0, tzinfo=UTC)
    _upcoming(conn, tip=tip)
    published = datetime(2026, 11, 1, 6, 0, tzinfo=UTC)
    _report(
        conn,
        "https://reports.example/fold",
        published,
        "ok",
        [{"team_id": 10, "player_raw": "Star Player", "player_id": 101, "status": "Doubtful"}],
    )
    first = datetime(2026, 11, 1, 1, 30, tzinfo=NY, fold=0)
    second = datetime(2026, 11, 1, 1, 30, tzinfo=NY, fold=1)
    assert first.astimezone(UTC) == datetime(2026, 11, 1, 5, 30, tzinfo=UTC)
    assert second.astimezone(UTC) == datetime(2026, 11, 1, 6, 30, tzinfo=UTC)
    before = build_features(conn, first)[0]
    after = build_features(conn, second)[0]
    assert before.features["injury_report_available"] == 0.0
    assert before.features["player_injury_doubtful"] == 0.0
    assert after.features["injury_report_available"] == 1.0
    assert after.features["player_injury_doubtful"] == 1.0


def test_injury_spring_forward_gap(conn: object) -> None:
    tip = datetime(2026, 3, 8, 23, 0, tzinfo=UTC)
    _upcoming(conn, tip=tip)
    gap = datetime(2026, 3, 8, 2, 30, tzinfo=NY)
    assert gap.astimezone(UTC) == datetime(2026, 3, 8, 7, 30, tzinfo=UTC)
    _report(
        conn,
        "https://reports.example/gap",
        datetime(2026, 3, 8, 7, 30, tzinfo=UTC),
        "ok",
        [{"team_id": 10, "player_raw": "Star Player", "player_id": 101, "status": "Probable"}],
    )
    at_gap = build_features(conn, gap)[0]
    before_gap = build_features(conn, datetime(2026, 3, 8, 7, 29, tzinfo=UTC))[0]
    assert at_gap.features["player_injury_probable"] == 1.0
    assert at_gap.features["injury_report_available"] == 1.0
    assert before_gap.features["injury_report_available"] == 0.0
    assert before_gap.features["player_injury_probable"] == 0.0


def test_failed_report_clears_injury_features(conn: object) -> None:
    _upcoming(conn)
    _report(
        conn,
        "https://reports.example/failed",
        REPORT_AT,
        "failed",
        [{"team_id": 10, "player_raw": "Star Player", "player_id": 101, "status": "Out"}],
    )
    row = build_features(conn, AS_OF)[0]
    assert row.features["injury_report_available"] == 0.0
    assert row.features["player_injury_out"] == 0.0
    assert row.features["team_teammates_out"] == 0.0


def test_empty_valid_report_is_present_with_zero_counts(conn: object) -> None:
    _upcoming(conn)
    _report(
        conn,
        "https://reports.example/empty",
        REPORT_AT,
        "empty_valid",
        [{"team_id": 10, "player_raw": "Star Player", "player_id": 101, "status": "Out"}],
    )
    row = build_features(conn, AS_OF)[0]
    assert row.features["injury_report_available"] == 1.0
    assert row.features["player_injury_out"] == 0.0
    assert row.features["team_teammates_out"] == 0.0
    assert row.features["opp_players_out"] == 0.0
    assert row.features["team_missing_min_out"] == 0.0


def test_missing_report_clears_injury_features(conn: object) -> None:
    _upcoming(conn)
    _report(
        conn,
        "https://reports.example/missing",
        REPORT_AT,
        "missing",
        [{"team_id": 10, "player_raw": "Star Player", "player_id": 101, "status": "Out"}],
    )
    row = build_features(conn, AS_OF)[0]
    assert row.features["injury_report_available"] == 0.0
    assert row.features["player_injury_out"] == 0.0


def test_newer_failed_report_hides_an_older_ok_report(conn: object) -> None:
    _upcoming(conn)
    _report(
        conn,
        "https://reports.example/older-ok",
        REPORT_AT,
        "ok",
        [{"team_id": 10, "player_raw": "Star Player", "player_id": 101, "status": "Questionable"}],
    )
    _report(
        conn,
        "https://reports.example/newer-failed",
        REPORT_AT + timedelta(minutes=30),
        "failed",
        [],
    )
    row = build_features(conn, AS_OF)[0]
    assert row.features["injury_report_available"] == 0.0
    assert row.features["player_injury_questionable"] == 0.0


def test_status_words_ignore_case_and_space(conn: object) -> None:
    _upcoming(conn)
    _player(conn, 102, 10, "Mate", "Player")
    _team(conn, 20, "OPP", "Opp Team")
    _player(conn, 201, 20, "Opp", "One")
    _report(
        conn,
        "https://reports.example/case",
        REPORT_AT,
        "ok",
        [
            {"team_id": 10, "player_raw": "Star Player", "player_id": 101, "status": "  OUT "},
            {"team_id": 10, "player_raw": "Mate Player", "player_id": 102, "status": "Available"},
            {"team_id": 20, "player_raw": "Opp One", "player_id": 201, "status": "PROBABLE"},
        ],
    )
    _odds(conn, 900, 102, "pts", TARGET_TIP, "3h", Decimal("4.5"), AS_OF)
    _odds(conn, 900, 201, "reb", TARGET_TIP, "3h", Decimal("3.5"), AS_OF)
    # 201's team_id is 20, and the game home is 10, so 201 is the away side
    # only if players.team_id is a participant. It is the away team. Good.
    rows = {(row.player_id, row.market): row for row in build_features(conn, AS_OF)}
    star = rows[(101, "pts")]
    mate = rows[(102, "pts")]
    opp = rows[(201, "reb")]
    assert star.features["player_injury_out"] == 1.0
    assert star.features["player_injury_questionable"] == 0.0
    assert mate.features["player_injury_out"] == 0.0
    assert mate.features["player_injury_probable"] == 0.0
    assert mate.features["injury_report_available"] == 1.0
    assert opp.features["player_injury_probable"] == 1.0
    assert opp.features["is_home"] == 0.0
    assert star.features["opp_players_out"] == 0.0


def test_no_report_marks_injury_unavailable(conn: object) -> None:
    _upcoming(conn)
    row = build_features(conn, AS_OF)[0]
    assert row.features["injury_report_available"] == 0.0
    assert row.features["player_injury_out"] == 0.0
    assert row.features["team_missing_min_out"] == 0.0


def test_markets_argument_rejects_unknown_names(conn: object) -> None:
    _history(conn)
    assert SNAPSHOT_POINTS == ("12h", "6h", "3h", "1h")
    only = build_features(conn, AS_OF, markets=["reb"])
    assert [row.market for row in only] == ["reb"]
    assert only[0].features["player_target_mean_5"] == 8.0
