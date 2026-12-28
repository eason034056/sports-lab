"""SPO-213: a traded player's current-team log keeps every current-season game."""

from __future__ import annotations

from datetime import UTC, date, datetime

from gamelog.build import build_team_log
from gamelog.query import load_log_rows

THROUGH = date(2026, 3, 7)
TIP = datetime(2026, 3, 7, 23, 0, tzinfo=UTC)
AS_OF = datetime(2026, 3, 8, 6, 45, tzinfo=UTC)


def _team(conn: object, team_id: int, abbr: str) -> None:
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO teams (team_id, abbreviation, full_name)
        VALUES (%(team_id)s, %(abbr)s, %(abbr)s)
        """,
        {"team_id": team_id, "abbr": abbr},
    )


def _player(conn: object, player_id: int, team_id: int, first: str, last: str) -> None:
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO players (player_id, first_name, last_name, full_name, position, team_id)
        VALUES (%(player_id)s, %(first)s, %(last)s, %(full)s, 'G', %(team_id)s)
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
) -> None:
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO games (
            game_id, season, season_type, tip_utc, status,
            home_team_id, away_team_id, available_at
        ) VALUES (
            %(game_id)s, '2025-26', 'regular', %(tip)s, 'Final',
            %(home)s, %(away)s, %(tip)s
        )
        """,
        {"game_id": game_id, "tip": tip, "home": home, "away": away},
    )


def _stat(
    conn: object,
    game_id: int,
    player_id: int,
    *,
    pts: float,
    team_id: int | None,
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
            %(game_id)s, %(player_id)s, %(game_date_et)s, TRUE, 30,
            %(pts)s, 1, 1, 1, 0, 0, %(available_at)s, %(team_id)s
        )
        """,
        {
            "game_id": game_id,
            "player_id": player_id,
            "game_date_et": game_date,
            "pts": pts,
            "available_at": TIP,
            "team_id": team_id,
        },
    )


def _names(logs: dict, team: str) -> list[str]:
    return [player.player for player in logs[team].players]


def _row(**overrides: object) -> dict[str, object]:
    row: dict[str, object] = {
        "player": "Casey North",
        "player_id": 10,
        "position": "G",
        "team": "LAL",
        "played_for": "BOS",
        "game_id": 1,
        "date_et": "2026-03-05",
        "home_abbr": "BOS",
        "away_abbr": "NYK",
        "minutes": 30,
        "pts": 18,
        "reb": 1,
        "ast": 1,
        "fg3m": 1,
        "stl": 0,
        "blk": 0,
        "starter": True,
    }
    row.update(overrides)
    return row


def test_build_files_a_pre_trade_game_on_the_current_club_with_the_old_venue() -> None:
    """Grouping uses the current club. Home and opponent use the club that played."""
    logs = build_team_log([_row()], THROUGH)
    assert _names(logs, "LAL") == ["Casey North"]
    assert _names(logs, "BOS") == []
    game = logs["LAL"].players[0].games[0]
    assert game["home"] is True
    assert game["opponent"] == "NYK"
    assert game["stats"]["pts"] == 18


def test_build_keeps_a_pre_trade_game_against_the_current_club() -> None:
    """A BOS home game versus LAL stays home, and the opponent is LAL."""
    logs = build_team_log(
        [_row(home_abbr="BOS", away_abbr="LAL", played_for="BOS", team="LAL")],
        THROUGH,
    )
    game = logs["LAL"].players[0].games[0]
    assert game["home"] is True
    assert game["opponent"] == "LAL"


def test_build_drops_a_row_when_neither_club_can_be_matched() -> None:
    """A current club that did not play, and no played_for, is omitted."""
    logs = build_team_log(
        [_row(played_for=None, team="LAL", home_abbr="BOS", away_abbr="NYK")],
        THROUGH,
    )
    assert _names(logs, "LAL") == []
    assert _names(logs, "BOS") == []


def test_traded_player_keeps_pre_trade_games_on_the_current_team_log(conn: object) -> None:
    """Pre-trade games stay on the current club file after players.team_id moves."""
    _team(conn, 1, "BOS")
    _team(conn, 2, "NYK")
    _team(conn, 3, "LAL")
    _player(conn, 10, 1, "Casey", "North")
    first = datetime(2026, 3, 5, 23, 0, tzinfo=UTC)
    _game(conn, 100, first, 1, 2)
    _stat(conn, 100, 10, pts=18, team_id=1)
    conn.execute("UPDATE players SET team_id = 3 WHERE player_id = 10")  # type: ignore[attr-defined]
    later = datetime(2026, 3, 6, 23, 0, tzinfo=UTC)
    _game(conn, 101, later, 3, 1)
    _stat(conn, 101, 10, pts=22, team_id=3)

    logs = build_team_log(load_log_rows(conn, THROUGH, as_of=AS_OF), THROUGH)
    assert _names(logs, "LAL") == ["Casey North"]
    assert _names(logs, "BOS") == []
    games = logs["LAL"].players[0].games
    assert [game["date_et"] for game in games] == ["2026-03-06", "2026-03-05"]
    assert games[0]["home"] is True
    assert games[0]["opponent"] == "BOS"
    assert games[0]["stats"]["pts"] == 22
    assert games[1]["home"] is True
    assert games[1]["opponent"] == "NYK"
    assert games[1]["stats"]["pts"] == 18


def test_pre_trade_game_against_the_current_club_keeps_the_old_home_flag(
    conn: object,
) -> None:
    """Casey played at home for BOS versus LAL. After the trade the opponent is LAL."""
    _team(conn, 1, "BOS")
    _team(conn, 3, "LAL")
    _player(conn, 10, 1, "Casey", "North")
    tip = datetime(2026, 3, 5, 23, 0, tzinfo=UTC)
    _game(conn, 110, tip, 1, 3)
    _stat(conn, 110, 10, pts=19, team_id=1)
    conn.execute("UPDATE players SET team_id = 3 WHERE player_id = 10")  # type: ignore[attr-defined]

    logs = build_team_log(load_log_rows(conn, THROUGH, as_of=AS_OF), THROUGH)
    assert _names(logs, "BOS") == []
    assert _names(logs, "LAL") == ["Casey North"]
    game = logs["LAL"].players[0].games[0]
    assert game["date_et"] == "2026-03-05"
    assert game["home"] is True
    assert game["opponent"] == "LAL"
    assert game["stats"]["pts"] == 19


def test_null_team_id_falls_back_to_the_current_club_when_that_club_played(
    conn: object,
) -> None:
    """Before backfill, a NULL team_id still uses players.team_id for the venue."""
    _team(conn, 1, "BOS")
    _team(conn, 2, "NYK")
    _player(conn, 10, 1, "Casey", "North")
    _game(conn, 120, TIP, 1, 2)
    _stat(conn, 120, 10, pts=15, team_id=None)
    logs = build_team_log(load_log_rows(conn, THROUGH, as_of=AS_OF), THROUGH)
    assert _names(logs, "BOS") == ["Casey North"]
    game = logs["BOS"].players[0].games[0]
    assert game["home"] is True
    assert game["opponent"] == "NYK"


def test_null_team_id_after_a_trade_does_not_crash_or_invent_a_club(conn: object) -> None:
    """A NULL team_id whose current club did not play is omitted, not filed elsewhere."""
    _team(conn, 1, "BOS")
    _team(conn, 2, "NYK")
    _team(conn, 3, "LAL")
    _player(conn, 10, 1, "Casey", "North")
    tip = datetime(2026, 3, 5, 23, 0, tzinfo=UTC)
    _game(conn, 130, tip, 1, 2)
    _stat(conn, 130, 10, pts=11, team_id=None)
    conn.execute("UPDATE players SET team_id = 3 WHERE player_id = 10")  # type: ignore[attr-defined]
    logs = build_team_log(load_log_rows(conn, THROUGH, as_of=AS_OF), THROUGH)
    assert _names(logs, "LAL") == []
    assert _names(logs, "BOS") == []
    assert _names(logs, "NYK") == []
