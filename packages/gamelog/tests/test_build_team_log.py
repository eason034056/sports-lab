"""build_team_log files games onto the thirty clubs without side effects."""

from __future__ import annotations

from datetime import datetime

import pytest
from gamelog.build import build_team_log, parse_through, to_document
from gamelog.schema import validate_team_log
from gamelog.teams import NBA_TEAMS, POSITIONS


def _row(
    *,
    player: str = "Casey North",
    player_id: int = 1,
    position: str = "G",
    team: str = "NYK",
    game_id: int = 1,
    date_et: str = "2026-11-01",
    home_abbr: str = "NYK",
    away_abbr: str = "BOS",
    minutes: float = 30,
    pts: float = 10,
    reb: float = 4,
    ast: float = 8,
    fg3m: float = 3,
    stl: float = 1,
    blk: float = 0,
    starter: object = None,
) -> dict[str, object]:
    return {
        "player": player,
        "player_id": player_id,
        "position": position,
        "team": team,
        "game_id": game_id,
        "date_et": date_et,
        "home_abbr": home_abbr,
        "away_abbr": away_abbr,
        "minutes": minutes,
        "pts": pts,
        "reb": reb,
        "ast": ast,
        "fg3m": fg3m,
        "stl": stl,
        "blk": blk,
        "starter": starter,
    }


def test_empty_rows_still_return_all_thirty_teams() -> None:
    """A club with no games gets an empty player list and does not raise."""
    logs = build_team_log([], "2026-11-11")
    assert list(logs) == list(NBA_TEAMS)
    assert all(log.players == () for log in logs.values())
    assert all(log.through == "2026-11-11" for log in logs.values())


def test_sparse_rows_are_skipped_instead_of_raising() -> None:
    """Bad positions, unknown clubs, future dates, and garbage stats drop out."""
    rows: list[object] = [
        "not a row",
        _row(player=" ", position="G"),
        _row(player="Skipped", position="Bench"),
        _row(player="Eden Brooks", player_id=2, position="F-G", pts="nope"),
        _row(player="Micah Lang", player_id=3, position="C", team="NSQ"),
        _row(
            player="Quinn Vale",
            player_id=4,
            position="G-F",
            team="NYK",
            home_abbr="LAL",
            away_abbr="BOS",
            date_et="2026-11-02",
        ),
        _row(
            player="Avery Stone",
            player_id=5,
            position="F-C",
            team="BOS",
            home_abbr="BOS",
            away_abbr="NYK",
            date_et="2026-12-01",
        ),
        _row(
            player="Drew Lane",
            player_id=6,
            position="G",
            team="BOS",
            home_abbr="BOS",
            away_abbr="NYK",
            date_et="2026-11-03",
            minutes=-1,
        ),
        _row(
            player="Blake Rowan",
            player_id=7,
            position="C",
            team="BOS",
            home_abbr="BOS",
            away_abbr="NYK",
            date_et="2026-11-04",
            minutes=8,
            pts=None,
            reb=None,
            ast=None,
            fg3m=None,
            stl=None,
            blk=None,
        ),
    ]
    logs = build_team_log(rows, "2026-11-11")  # type: ignore[arg-type]
    assert logs["NYK"].players == ()
    assert [player.player for player in logs["BOS"].players] == ["Blake Rowan"]
    game = logs["BOS"].players[0].games[0]
    assert game["stats"]["pts"] == 0
    assert game["stats"]["pra"] == 0
    assert logs["BOS"].players[0].position == "C"
    assert logs["BOS"].players[0].form["pts"].form == "0/1 · 0%"


def test_reversed_position_aliases_and_every_bdl_position() -> None:
    """F-G and C-F land on the five labels the frontend enum allows."""
    specs = [
        ("G", "Casey North", 1),
        ("F", "Eden Brooks", 2),
        ("C", "Micah Lang", 3),
        ("F-G", "Quinn Vale", 4),
        ("C-F", "Avery Stone", 5),
    ]
    rows = [
        _row(player=name, player_id=player_id, position=position, game_id=player_id)
        for position, name, player_id in specs
    ]
    logs = build_team_log(rows, "2026-11-11")
    positions = {player.player: player.position for player in logs["NYK"].players}
    assert positions == {
        "Avery Stone": "F-C",
        "Casey North": "G",
        "Eden Brooks": "F",
        "Micah Lang": "C",
        "Quinn Vale": "G-F",
    }
    assert set(positions.values()) == set(POSITIONS)


def test_a_specific_position_keeps_the_player_in_the_log() -> None:
    """BallDontLie lists a few players as SG or PF instead of G or F."""
    specs = [("PG", "G"), ("SG", "G"), ("SF", "F"), ("PF", "F")]
    rows = [
        _row(player=stored, player_id=index, position=stored, game_id=index)
        for index, (stored, _published) in enumerate(specs, start=1)
    ]
    players = build_team_log(rows, "2026-11-11")["NYK"].players
    assert {player.player: player.position for player in players} == dict(specs)


def test_team_switch_keeps_a_game_only_when_that_team_played() -> None:
    """Each row follows its own team, and a club that did not play is dropped."""
    rows = [
        _row(
            team="BOS",
            home_abbr="BOS",
            away_abbr="NYK",
            date_et="2026-11-01",
            game_id=1,
            pts=12,
        ),
        _row(
            team="NYK",
            home_abbr="NYK",
            away_abbr="LAL",
            date_et="2026-11-08",
            game_id=2,
            pts=20,
        ),
        _row(
            team="NYK",
            home_abbr="BOS",
            away_abbr="LAL",
            date_et="2026-11-03",
            game_id=3,
            pts=40,
        ),
    ]
    logs = build_team_log(rows, "2026-11-11")
    bos = logs["BOS"].players[0]
    nyk = logs["NYK"].players[0]
    assert [game["date_et"] for game in bos.games] == ["2026-11-01"]
    assert bos.games[0]["home"] is True
    assert bos.games[0]["opponent"] == "NYK"
    assert [game["date_et"] for game in nyk.games] == ["2026-11-08"]
    assert nyk.games[0]["home"] is True
    assert nyk.games[0]["opponent"] == "LAL"
    assert logs["LAL"].players == ()


def test_games_are_newest_first_and_the_document_omits_form() -> None:
    """The file matches the frontend keys, including a zero-minute DNP."""
    rows = [
        _row(date_et="2026-11-01", game_id=1, minutes=30, pts=16),
        _row(date_et="2026-11-11", game_id=2, minutes=0, pts=99, reb=0, ast=0, fg3m=0),
        _row(date_et="2026-11-01", game_id=3, minutes=30, pts=4),
    ]
    logs = build_team_log(rows, "2026-11-11")
    player = logs["NYK"].players[0]
    assert [game["date_et"] for game in player.games] == ["2026-11-11", "2026-11-01"]
    assert player.games[1]["stats"]["pts"] == 4
    assert player.games[0]["minutes"] == 0
    assert player.form["pts"].l10_n == 1
    assert player.form["pts"].default_line == 4
    document = to_document(logs["NYK"])
    assert set(document) == {"through", "team", "players"}
    game = document["players"][0]["games"][0]
    assert set(game) == {"date_et", "opponent", "home", "minutes", "starter", "stats"}
    assert list(game["stats"]) == [
        "pts",
        "reb",
        "ast",
        "fg3m",
        "stl",
        "blk",
        "pr",
        "pa",
        "ra",
        "pra",
    ]
    assert "form" not in document["players"][0]


@pytest.mark.parametrize(
    ("stored", "published"), [(True, True), (False, False), (None, None), ("yes", None), (1, None)]
)
def test_starter_is_published_as_stored_or_null(stored: object, published: bool | None) -> None:
    """Null means the lineup was never recorded, which is not the same as the bench."""
    document = to_document(build_team_log([_row(starter=stored)], "2026-11-11")["NYK"])
    game = document["players"][0]["games"][0]
    assert game["starter"] is published
    validate_team_log(document)


def test_a_row_without_a_starter_column_still_publishes() -> None:
    row = _row()
    del row["starter"]
    document = to_document(build_team_log([row], "2026-11-11")["NYK"])
    assert document["players"][0]["games"][0]["starter"] is None


def test_combo_stats_are_the_sums_the_frontend_reads() -> None:
    """pr, pa, ra, and pra are the counting columns added together."""
    logs = build_team_log([_row(pts=22, reb=4, ast=8, fg3m=3, stl=1, blk=0)], "2026-11-11")
    stats = logs["NYK"].players[0].games[0]["stats"]
    assert stats == {
        "pts": 22,
        "reb": 4,
        "ast": 8,
        "fg3m": 3,
        "stl": 1,
        "blk": 0,
        "pr": 26,
        "pa": 30,
        "ra": 12,
        "pra": 34,
    }


def test_through_rejects_a_timestamp_and_an_impossible_day() -> None:
    """The cutoff is an Eastern calendar date, not an instant."""
    with pytest.raises(TypeError):
        parse_through(datetime(2026, 11, 11, 4, 0))
    with pytest.raises(ValueError):
        build_team_log([], "2026-02-31")
    with pytest.raises(ValueError):
        build_team_log([], "11/11/2026")
