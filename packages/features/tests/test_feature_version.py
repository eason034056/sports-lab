"""Fixed rows in, recorded feature values out, tied to ``FEATURE_VERSION``."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from features import FEATURE_NAMES, build_roster_features, contract

HOME, AWAY, OUTSIDE = 1, 2, 3
STAR, HOME_OUT, HOME_DOUBTFUL = 10, 11, 12
AWAY_OUT, AWAY_QUESTIONABLE, AWAY_PROBABLE = 20, 21, 22
OUTSIDE_STAR, NO_CLUB = 30, 31
CLUB_TODAY = {
    STAR: HOME,
    HOME_OUT: HOME,
    HOME_DOUBTFUL: HOME,
    AWAY_OUT: AWAY,
    AWAY_QUESTIONABLE: AWAY,
    AWAY_PROBABLE: AWAY,
    OUTSIDE_STAR: OUTSIDE,
    NO_CLUB: OUTSIDE,
}
TARGET_GAME = 100
TIP = datetime(2026, 3, 1, 0, 0, tzinfo=UTC)
REPORT_AT = TIP - timedelta(hours=3)
MATCHUPS = ((HOME, OUTSIDE), (AWAY, HOME), (OUTSIDE, AWAY))
LAST_SEASON_DAYS = (340, 336, 331, 327, 322, 318)
THIS_SEASON_DAYS = (40, 37, 33, 30, 26, 23, 19, 16, 12, 9, 6, 4, 1)
FIRST_GAME_AFTER_THE_TRADE = 13
SAT_OUT = (10, HOME_OUT)
NO_REBOUNDS = (12, STAR)

SCORED = (
    (12, STAR, "pts"),
    (1, STAR, "pra"),
    (1, HOME_OUT, "reb"),
    (1, HOME_DOUBTFUL, "ast"),
    (1, AWAY_QUESTIONABLE, "pts"),
    (1, AWAY_PROBABLE, "fg3m"),
)

RECORDED_VERSION = 2
RECORDED = {
    "player_target_mean_5": (13.0, 21.8, 5.8, 4.2, 17.8, 2.2),
    "player_target_mean_10": (13.8, 22.0, 5.3, 4.5, 14.9, 2.0),
    "player_target_mean_season": (13.3333, 23.25, 5.0, 4.3333, 15.625, 2.125),
    "player_target_ewma_5": (12.953, 23.4584, 4.4227, 4.1908, 16.6347, 2.604),
    "player_target_ewma_10": (12.6089, 22.8475, 4.4116, 4.2285, 16.3527, 2.3822),
    "player_target_std_10": (7.671, 11.1654, 3.401, 1.5811, 7.0781, 1.4907),
    "player_min_mean_5": (25.2, 25.2, 25.6, 30.2, 31.4, 27.6),
    "player_min_mean_10": (28.7, 28.7, 28.6, 28.3, 28.5, 28.9),
    "player_min_ewma_5": (27.7776, 27.7776, 25.7644, 31.2874, 30.8097, 27.7606),
    "player_pts_mean_5": (13.0, 13.0, 13.4, 9.2, 17.8, 13.6),
    "player_reb_mean_5": (6.2, 6.2, 5.8, 4.4, 4.2, 5.0),
    "player_ast_mean_5": (4.6, 4.6, 6.2, 4.2, 2.4, 5.8),
    "player_fg3m_mean_5": (1.8, 1.8, 2.8, 1.8, 2.2, 2.2),
    "player_stl_mean_5": (1.2, 1.2, 2.2, 0.8, 2.2, 0.8),
    "player_blk_mean_5": (1.2, 1.2, 1.4, 0.4, 1.6, 0.6),
    "player_games_played": (13.0, 13.0, 12.0, 13.0, 12.0, 12.0),
    "player_starter_rate_5": (1.0, 1.0, 0.6, 0.4, 1.0, 0.4),
    "player_starter_rate_10": (0.7, 0.7, 0.6, 0.5, 1.0, 0.5),
    "is_home": (1.0, 1.0, 1.0, 1.0, 0.0, 0.0),
    "rest_days": (1.0, 1.0, 1.0, 1.0, 4.0, 4.0),
    "is_b2b": (1.0, 1.0, 1.0, 1.0, 0.0, 0.0),
    "team_pts_mean_5": (31.4, 31.4, 31.4, 31.4, 44.2, 44.2),
    "team_pts_ewma_5": (33.5091, 33.5091, 33.5091, 33.5091, 45.6222, 45.6222),
    "team_target_stat_mean_5": (31.4, 59.8, 14.8, 13.6, 44.2, 6.6),
    "team_games_played": (13.0, 13.0, 13.0, 13.0, 12.0, 12.0),
    "opp_pts_allowed_mean_5": (25.6, 25.6, 25.6, 25.6, 22.2, 22.2),
    "opp_pts_allowed_ewma_5": (23.4027, 23.4027, 23.4027, 23.4027, 20.1421, 20.1421),
    "opp_target_stat_allowed_mean_5": (25.6, 43.2, 10.8, 6.8, 22.2, 4.0),
    "opp_games_played": (12.0, 12.0, 12.0, 12.0, 13.0, 13.0),
    "injury_report_available": (0.0, 1.0, 1.0, 1.0, 1.0, 1.0),
    "player_injury_out": (0.0, 0.0, 1.0, 0.0, 0.0, 0.0),
    "player_injury_doubtful": (0.0, 0.0, 0.0, 1.0, 0.0, 0.0),
    "player_injury_questionable": (0.0, 0.0, 0.0, 0.0, 1.0, 0.0),
    "player_injury_probable": (0.0, 0.0, 0.0, 0.0, 0.0, 1.0),
    "team_teammates_out": (0.0, 1.0, 0.0, 1.0, 1.0, 1.0),
    "team_teammates_doubtful": (0.0, 1.0, 1.0, 0.0, 0.0, 0.0),
    "team_teammates_questionable": (0.0, 0.0, 0.0, 0.0, 0.0, 1.0),
    "team_missing_min_out": (0.0, 25.6, 0.0, 25.6, 26.8, 26.8),
    "opp_players_out": (0.0, 1.0, 1.0, 1.0, 1.0, 1.0),
}


def _club_then(game: int, player_id: int) -> int | None:
    if player_id == STAR and game < FIRST_GAME_AFTER_THE_TRADE:
        return OUTSIDE
    return None if player_id == NO_CLUB else CLUB_TODAY[player_id]


def _seed(conn: object) -> None:
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO teams (team_id, abbreviation, full_name)
        VALUES (1, 'HOM', 'Home'), (2, 'AWY', 'Away'), (3, 'OUT', 'Outside')
        """
    )
    for player_id, club in CLUB_TODAY.items():
        conn.execute(  # type: ignore[attr-defined]
            """
            INSERT INTO players (player_id, first_name, last_name, full_name, team_id)
            VALUES (%s, 'Some', 'Player', 'Some Player', %s)
            """,
            (player_id, club),
        )
    for game, days in enumerate(LAST_SEASON_DAYS + THIS_SEASON_DAYS):
        season = "2024-25" if days in LAST_SEASON_DAYS else "2025-26"
        home, away = MATCHUPS[game % len(MATCHUPS)]
        _game(conn, game, season, TIP - timedelta(days=days), home, away)
        for player_id, club in CLUB_TODAY.items():
            if (_club_then(game, player_id) or club) in (home, away):
                _box(conn, game, player_id)
    _game(conn, TARGET_GAME, "2025-26", TIP, HOME, AWAY)
    _injury_report(conn)


def _game(conn: object, game_id: int, season: str, tip: datetime, home: int, away: int) -> None:
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO games (
            game_id, season, season_type, tip_utc, status,
            home_team_id, away_team_id, available_at
        ) VALUES (%s, %s, 'regular', %s, 'Final', %s, %s, %s)
        """,
        (game_id, season, tip, home, away, min(tip, TIP - timedelta(days=30))),
    )


def _box(conn: object, game: int, player: int) -> None:
    sat_out = (game, player) == SAT_OUT
    stats = (
        18 + (game * 11 + player * 13) % 21,
        2 + (game * 7 + player * 5) % 23,
        None if (game, player) == NO_REBOUNDS else (game * 5 + player * 3) % 11,
        (game * 3 + player * 7) % 9,
        (game + player) % 5,
        (game * 2 + player) % 4,
        (game + player * 2) % 3,
    )
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO player_game_stats (
            game_id, player_id, game_date_et, starter, "min",
            pts, reb, ast, fg3m, stl, blk, available_at, team_id
        )
        SELECT game_id, %s, game_date_et, %s, %s, %s, %s, %s, %s, %s, %s,
               tip_utc + interval '4 hours', %s
        FROM games WHERE game_id = %s
        """,
        (
            player,
            (game + player) % 3 != 0,
            *((0,) * len(stats) if sat_out else stats),
            _club_then(game, player),
            game,
        ),
    )


def _injury_report(conn: object) -> None:
    report_id = conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO injury_reports (url, published_at_et, sha256, s3_key, parse_status)
        VALUES ('https://example.test/report.pdf', %s, %s, 'report.pdf', 'ok')
        RETURNING report_id
        """,
        (REPORT_AT, "ab" * 32),
    ).fetchone()["report_id"]
    for player_id, status in (
        (HOME_OUT, "Out"),
        (HOME_DOUBTFUL, "Doubtful"),
        (AWAY_OUT, "Out"),
        (AWAY_QUESTIONABLE, "Questionable"),
        (AWAY_PROBABLE, "Probable"),
    ):
        conn.execute(  # type: ignore[attr-defined]
            """
            INSERT INTO injury_report_rows (
                report_id, team_id, player_raw, player_id, status, reason, match_method
            ) VALUES (%s, %s, %s, %s, %s, 'ankle', 'exact')
            """,
            (report_id, CLUB_TODAY[player_id], f"Player {player_id}", player_id, status),
        )


def _feature_values(conn: object) -> dict[str, tuple[float, ...]]:
    scored = [
        _features(conn, hours=hours, player_id=player_id, market=market)
        for hours, player_id, market in SCORED
    ]
    return {name: tuple(row[name] for row in scored) for name in FEATURE_NAMES}


def _features(conn: object, *, hours: int, player_id: int, market: str) -> dict[str, float]:
    rows = build_roster_features(
        conn, TARGET_GAME, TIP - timedelta(hours=hours), f"{hours}h", markets=(market,)
    )
    return dict(next(row for row in rows if row.player_id == player_id).features)


def test_feature_values_match_the_recorded_version(conn: object) -> None:
    """The same rows must give the same values until ``FEATURE_VERSION`` goes up."""
    _seed(conn)
    values = _feature_values(conn)

    assert contract.FEATURE_VERSION == RECORDED_VERSION
    changed = {
        name: values[name]
        for name in FEATURE_NAMES
        if values[name] != pytest.approx(RECORDED.get(name), abs=1e-4)
    }
    assert not changed, (
        "Feature values changed, so models trained before this change would score wrong inputs. "
        "Add 1 to FEATURE_VERSION, record the new values here, and retrain before the release."
    )


def test_recorded_rows_exercise_every_feature(conn: object) -> None:
    """A feature with one value everywhere could change without a failure."""
    _seed(conn)

    constant = [name for name, values in _feature_values(conn).items() if len(set(values)) == 1]

    assert constant == []
