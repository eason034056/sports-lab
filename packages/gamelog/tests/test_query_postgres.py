"""Point-in-time rows from Postgres, including Eastern date boundaries."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from gamelog.build import build_team_log
from gamelog.publish import LocalDirectoryTarget, build_manifest, documents_from
from gamelog.query import load_log_rows
from gamelog.schema import validate_manifest, validate_team_log
from gamelog.teams import NBA_TEAMS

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


def _player(
    conn: object,
    player_id: int,
    team_id: int,
    first: str,
    last: str,
    position: str = "G",
) -> None:
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO players (player_id, first_name, last_name, full_name, position, team_id)
        VALUES (%(player_id)s, %(first)s, %(last)s, %(full)s, %(position)s, %(team_id)s)
        """,
        {
            "player_id": player_id,
            "first": first,
            "last": last,
            "full": f"{first} {last}",
            "position": position,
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
    season_type: str = "regular",
    status: str | None = "Final",
) -> None:
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO games (
            game_id, season, season_type, tip_utc, status,
            home_team_id, away_team_id, available_at
        ) VALUES (
            %(game_id)s, %(season)s, %(season_type)s, %(tip)s, %(status)s,
            %(home)s, %(away)s, %(available_at)s
        )
        """,
        {
            "game_id": game_id,
            "season": season,
            "season_type": season_type,
            "tip": tip,
            "status": status,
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
    pts: float = 10,
    starter: bool | None = True,
    team_id: int | None = None,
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
            %(pts)s, 1, 1, 1, 0, 0, %(available_at)s, %(team_id)s
        )
        """,
        {
            "game_id": game_id,
            "player_id": player_id,
            "game_date_et": game_date,
            "minutes": minutes,
            "pts": pts,
            "starter": starter,
            "available_at": available_at,
            "team_id": team_id,
        },
    )


def _names(logs: dict, team: str) -> list[str]:
    return [player.player for player in logs[team].players]


def test_traded_player_keeps_pre_trade_games_on_the_current_team_log(conn: object) -> None:
    """A stored per-game club keeps the old game on the current club's file."""
    _team(conn, 1, "BOS")
    _team(conn, 2, "NYK")
    _team(conn, 3, "LAL")
    _player(conn, 10, 1, "Casey", "North")
    _game(conn, 100, TIP, 1, 2, TIP)
    _stat(conn, 100, 10, 30, TIP, pts=18, team_id=1)
    logs = build_team_log(load_log_rows(conn, THROUGH, as_of=AS_OF), THROUGH)
    assert _names(logs, "BOS") == ["Casey North"]
    assert logs["BOS"].players[0].games[0]["home"] is True
    assert logs["BOS"].players[0].games[0]["opponent"] == "NYK"
    assert _names(logs, "NYK") == []

    conn.execute("UPDATE players SET team_id = 3 WHERE player_id = 10")  # type: ignore[attr-defined]
    moved = build_team_log(load_log_rows(conn, THROUGH, as_of=AS_OF), THROUGH)
    assert _names(moved, "BOS") == []
    assert _names(moved, "NYK") == []
    assert _names(moved, "LAL") == ["Casey North"]
    pre_trade = moved["LAL"].players[0].games[0]
    assert pre_trade["home"] is True
    assert pre_trade["opponent"] == "NYK"
    assert pre_trade["stats"]["pts"] == 18

    later_tip = datetime(2026, 3, 6, 23, 0, tzinfo=UTC)
    _game(conn, 101, later_tip, 3, 1, later_tip)
    _stat(conn, 101, 10, 28, later_tip, pts=22, team_id=3)
    current = build_team_log(load_log_rows(conn, THROUGH, as_of=AS_OF), THROUGH)
    assert _names(current, "LAL") == ["Casey North"]
    games = current["LAL"].players[0].games
    assert [game["date_et"] for game in games] == ["2026-03-07", "2026-03-06"]
    assert games[0]["home"] is True
    assert games[0]["opponent"] == "NYK"
    assert games[0]["stats"]["pts"] == 18
    assert games[1]["home"] is True
    assert games[1]["opponent"] == "BOS"
    assert games[1]["stats"]["pts"] == 22


def test_pre_trade_game_against_the_current_club_keeps_the_old_venue(conn: object) -> None:
    """Casey played at home for BOS versus LAL. After the trade the opponent is LAL."""
    columns = conn.execute(  # type: ignore[attr-defined]
        """
        SELECT column_name
        FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = 'player_game_stats'
        ORDER BY ordinal_position
        """
    ).fetchall()
    names = [row["column_name"] for row in columns]
    assert "team_id" in names
    assert names == [
        "game_id",
        "player_id",
        "game_date_et",
        "starter",
        "min",
        "pts",
        "reb",
        "ast",
        "fg3m",
        "stl",
        "blk",
        "available_at",
        "team_id",
    ]

    _team(conn, 1, "BOS")
    _team(conn, 3, "LAL")
    _player(conn, 10, 1, "Casey", "North")
    tip = datetime(2026, 3, 5, 23, 0, tzinfo=UTC)
    _game(conn, 110, tip, 1, 3, tip)
    _stat(conn, 110, 10, 30, tip, pts=19, team_id=1)
    before = build_team_log(load_log_rows(conn, THROUGH, as_of=AS_OF), THROUGH)
    assert _names(before, "BOS") == ["Casey North"]
    original = before["BOS"].players[0].games[0]
    assert original["home"] is True
    assert original["opponent"] == "LAL"

    conn.execute("UPDATE players SET team_id = 3 WHERE player_id = 10")  # type: ignore[attr-defined]
    after = build_team_log(load_log_rows(conn, THROUGH, as_of=AS_OF), THROUGH)
    assert _names(after, "BOS") == []
    assert _names(after, "LAL") == ["Casey North"]
    kept = after["LAL"].players[0].games[0]
    assert kept["date_et"] == "2026-03-05"
    assert kept["home"] is True
    assert kept["opponent"] == "LAL"
    assert kept["stats"]["pts"] == 19


def test_dst_boundary_uses_the_eastern_date_of_the_tip(conn: object) -> None:
    """A tip just before midnight ET stays on the previous date. After it, it does not."""
    _team(conn, 1, "BOS")
    _team(conn, 2, "NYK")
    _player(conn, 10, 1, "Casey", "North")
    _player(conn, 11, 2, "Eden", "Brooks", position="F")
    before = datetime(2026, 3, 8, 4, 30, tzinfo=UTC)
    after = datetime(2026, 3, 8, 5, 30, tzinfo=UTC)
    _game(conn, 200, before, 1, 2, before)
    _stat(conn, 200, 10, 30, before, pts=15)
    _game(conn, 201, after, 2, 1, datetime(2026, 3, 7, 12, 0, tzinfo=UTC))
    _stat(conn, 201, 11, 30, datetime(2026, 3, 7, 12, 0, tzinfo=UTC), pts=9)
    logs = build_team_log(load_log_rows(conn, THROUGH, as_of=AS_OF), THROUGH)
    assert _names(logs, "BOS") == ["Casey North"]
    assert logs["BOS"].players[0].games[0]["date_et"] == "2026-03-07"
    assert _names(logs, "NYK") == []


def test_last_night_is_published_once_its_box_score_is_known(conn: object) -> None:
    """Box scores arrive after midnight, so the publish time decides, not the game date."""
    _team(conn, 1, "BOS")
    _team(conn, 2, "NYK")
    _player(conn, 10, 1, "Casey", "North")
    _player(conn, 11, 1, "Eden", "Brooks", position="F")
    publish = datetime(2026, 3, 8, 6, 45, tzinfo=UTC)
    _game(conn, 300, TIP, 1, 2, publish)
    _stat(conn, 300, 10, 30, publish, pts=11)
    _stat(conn, 300, 11, 30, publish + timedelta(seconds=1), pts=12)

    logs = build_team_log(load_log_rows(conn, THROUGH, as_of=publish), THROUGH)
    assert _names(logs, "BOS") == ["Casey North"]


def test_a_game_after_through_is_omitted_even_when_it_is_known(conn: object) -> None:
    """``as_of`` does not widen the date range."""
    _team(conn, 1, "BOS")
    _team(conn, 2, "NYK")
    _player(conn, 10, 1, "Casey", "North")
    next_day = TIP + timedelta(days=1)
    _game(conn, 301, next_day, 1, 2, next_day)
    _stat(conn, 301, 10, 30, next_day)
    logs = build_team_log(load_log_rows(conn, THROUGH, as_of=AS_OF), THROUGH)
    assert _names(logs, "BOS") == []


def test_game_available_at_in_the_future_hides_an_otherwise_ready_stat(conn: object) -> None:
    """Both stamps have to be knowable. A later game row hides the stat."""
    _team(conn, 1, "BOS")
    _team(conn, 2, "NYK")
    _player(conn, 10, 1, "Casey", "North")
    _game(conn, 310, TIP, 1, 2, AS_OF + timedelta(seconds=1))
    _stat(conn, 310, 10, 30, TIP)
    logs = build_team_log(load_log_rows(conn, THROUGH, as_of=AS_OF), THROUGH)
    assert _names(logs, "BOS") == []


def test_scheduled_preseason_and_prior_season_rows_are_omitted(conn: object) -> None:
    """Only counting, completed games from the season that contains through."""
    _team(conn, 1, "BOS")
    _team(conn, 2, "NYK")
    _player(conn, 10, 1, "Casey", "North")
    _player(conn, 11, 1, "Eden", "Brooks", position="F")
    _player(conn, 12, 1, "Micah", "Lang", position="C")
    _player(conn, 13, 1, "Quinn", "Vale", position="G-F")
    _player(conn, 14, 1, "Avery", "Stone", position="F-C")
    _game(conn, 400, TIP, 1, 2, TIP, status="Scheduled")
    _stat(conn, 400, 10, 30, TIP)
    _game(conn, 401, TIP, 1, 2, TIP, season_type="preseason")
    _stat(conn, 401, 11, 30, TIP)
    old_tip = datetime(2025, 3, 7, 23, 0, tzinfo=UTC)
    _game(conn, 402, old_tip, 1, 2, old_tip, season="2024-25")
    _stat(conn, 402, 12, 30, old_tip)
    _game(conn, 403, TIP, 1, 2, TIP, status="Final/OT")
    _stat(conn, 403, 13, 30, TIP, pts=21)
    _game(conn, 404, TIP, 1, 2, TIP, status=None)
    _stat(conn, 404, 14, 12, TIP, pts=8)
    logs = build_team_log(load_log_rows(conn, THROUGH, as_of=AS_OF), THROUGH)
    assert _names(logs, "BOS") == ["Avery Stone", "Quinn Vale"]
    by_name = {player.player: player for player in logs["BOS"].players}
    assert by_name["Quinn Vale"].games[0]["stats"]["pts"] == 21
    assert by_name["Avery Stone"].form["pts"].l10_n == 1
    assert by_name["Avery Stone"].form["pts"].l10_pushes == 1


def test_starter_flag_reaches_the_team_file(conn: object) -> None:
    _team(conn, 1, "BOS")
    _team(conn, 2, "NYK")
    _player(conn, 10, 1, "Casey", "North")
    _player(conn, 11, 1, "Eden", "Brooks")
    _player(conn, 12, 1, "Micah", "Lang")
    _game(conn, 500, TIP, 1, 2, TIP)
    _stat(conn, 500, 10, 30, TIP, starter=True)
    _stat(conn, 500, 11, 12, TIP, starter=False)
    _stat(conn, 500, 12, 20, TIP, starter=None)
    document = documents_from(build_team_log(load_log_rows(conn, THROUGH, as_of=AS_OF), THROUGH))[
        "BOS"
    ]
    flags = {player["player"]: player["games"][0]["starter"] for player in document["players"]}
    assert flags == {"Casey North": True, "Eden Brooks": False, "Micah Lang": None}


def test_publish_writes_thirty_files_from_postgres(conn: object, tmp_path: Path) -> None:
    """A zero-minute row is in the file, and every other club is still written."""
    _team(conn, 1, "BOS")
    _team(conn, 2, "NYK")
    _player(conn, 10, 1, "Casey", "North")
    _game(conn, 500, TIP, 1, 2, TIP)
    _stat(conn, 500, 10, 0, TIP, pts=0)
    logs = build_team_log(load_log_rows(conn, THROUGH, as_of=AS_OF), THROUGH)
    assert logs["BOS"].players[0].games[0]["minutes"] == 0
    assert logs["BOS"].players[0].form["pts"].l10_n == 0
    assert logs["BOS"].players[0].form["pts"].form == "0/0"
    documents = documents_from(logs)
    manifest = build_manifest("pit", THROUGH.isoformat())
    LocalDirectoryTarget(tmp_path).publish("pit", documents, manifest)
    loaded = json.loads((tmp_path / "manifest.json").read_text())
    validate_manifest(loaded)
    assert loaded["teams"] == list(NBA_TEAMS)
    for team in NBA_TEAMS:
        document = json.loads((tmp_path / "v" / "pit" / f"{team}.json").read_text())
        validate_team_log(document)
    bos = json.loads((tmp_path / "v" / "pit" / "BOS.json").read_text())
    assert bos["players"][0]["games"][0]["minutes"] == 0
    assert bos["players"][0]["position"] == "G"
