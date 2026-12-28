"""Box scores keep zero minutes, hash diffs, and starter flags."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from ingest.bdl_client import BdlApiError
from ingest.box_scores import ingest_box_scores
from ingest.minutes import InvalidStatError, parse_minutes
from ingest.schedule import ingest_schedule
from synthetic import GAME_DATE, NOW, FakeBdl, box, game, stat_line, team


def test_parse_minutes_keeps_zero_and_reads_clock_time():
    assert parse_minutes("0") == Decimal("0.0000")
    assert parse_minutes("0:00") == Decimal("0.0000")
    assert parse_minutes("00:00") == Decimal("0.0000")
    assert parse_minutes(0) == Decimal("0.0000")
    assert parse_minutes(0.0) == Decimal("0.0000")
    assert parse_minutes("36:22") == Decimal("36.3667")
    assert parse_minutes("21:35") == Decimal("21.5833")
    assert parse_minutes("0:01") == Decimal("0.0167")
    assert parse_minutes("30") == Decimal("30.0000")
    assert parse_minutes("0") is not None


@pytest.mark.parametrize(
    "value",
    [
        "NaN",
        "Infinity",
        "-Infinity",
        float("nan"),
        float("inf"),
        float("-inf"),
        "-1",
        "-0:01",
        "",
        None,
    ],
)
def test_parse_minutes_rejects_non_finite_and_negative(value):
    with pytest.raises(InvalidStatError):
        parse_minutes(value)


def _load(conn, payloads, boxes):
    fake = FakeBdl(games={"regular": payloads}, boxes=boxes)
    ingest_schedule(conn, fake, [GAME_DATE], available_at=NOW)
    return fake


def test_zero_minutes_are_stored_and_a_repeat_is_unchanged(conn):
    fake = _load(conn, [game()], {(GAME_DATE, "regular"): [box()]})
    first_at = NOW
    second_at = datetime(2026, 1, 15, 18, 0, tzinfo=UTC)
    first = ingest_box_scores(conn, fake, [GAME_DATE], available_at=first_at)
    second = ingest_box_scores(conn, fake, [GAME_DATE], available_at=second_at)
    assert first.as_dict()["inserted"] == 1
    assert second.as_dict()["unchanged"] == 1
    assert second.updated == 0
    assert second.inserted == 0
    row = conn.execute(
        'SELECT starter, "min", pts, available_at FROM player_game_stats WHERE player_id = 9001'
    ).fetchone()
    assert row["min"] == 0
    assert row["min"] is not None
    assert row["pts"] == 0
    assert row["starter"] is None
    assert row["available_at"] == first_at


def test_changed_stat_updates_and_keeps_the_hash_diff(conn):
    fake = _load(conn, [game()], {(GAME_DATE, "regular"): [box()]})
    ingest_box_scores(conn, fake, [GAME_DATE], available_at=NOW)
    changed = box(
        players_home=[stat_line(minutes="36:22", pts=23, reb=7, ast=1, fg3m=5, stl=1, blk=0)]
    )
    fake._boxes[(GAME_DATE, "regular")] = [changed]
    later = datetime(2026, 1, 15, 19, 0, tzinfo=UTC)
    diff = ingest_box_scores(conn, fake, [GAME_DATE], available_at=later)
    assert diff.updated == 1
    assert diff.unchanged == 0
    assert diff.inserted == 0
    row = conn.execute(
        'SELECT "min", pts, reb, ast, fg3m, stl, blk, available_at FROM player_game_stats'
    ).fetchone()
    assert row["min"] == Decimal("36.3667")
    assert row["pts"] == 23
    assert row["fg3m"] == 5
    assert row["available_at"] == later


def test_same_player_and_date_on_a_second_game_is_quarantined(conn):
    east = team(503, "ESQ", "East Squad")
    west = team(504, "WSQ", "West Squad")
    second = game(7002, home=east, away=west)
    boxes = {
        (GAME_DATE, "regular"): [
            box(players_home=[stat_line(minutes="0", pts=1)]),
            box(
                7002,
                home=east,
                away=west,
                players_home=[stat_line(minutes="12:00", pts=9, team_id=503)],
            ),
        ]
    }
    fake = _load(conn, [game(), second], boxes)
    diff = ingest_box_scores(conn, fake, [GAME_DATE], available_at=NOW)
    assert diff.inserted == 1
    assert diff.quarantined == 1
    active = conn.execute("SELECT game_id, pts FROM player_game_stats").fetchall()
    assert active == [{"game_id": 7001, "pts": Decimal("1")}]
    quarantined = conn.execute("SELECT game_id, source FROM stats_quarantine").fetchall()
    assert quarantined == [{"game_id": 7002, "source": "bdl"}]


def test_non_finite_minutes_are_rejected_and_the_other_row_is_kept(conn):
    players = [
        stat_line(9001, minutes="NaN", pts=4),
        stat_line(9002, minutes="0", pts=3, first="Blair", last="One"),
    ]
    fake = _load(conn, [game()], {(GAME_DATE, "regular"): [box(players_home=players)]})
    diff = ingest_box_scores(conn, fake, [GAME_DATE], available_at=NOW)
    assert diff.rejected == 1
    assert diff.inserted == 1
    rows = conn.execute('SELECT player_id, "min" FROM player_game_stats').fetchall()
    assert rows == [{"player_id": 9002, "min": Decimal("0")}]


def test_box_without_an_id_matches_the_stored_game(conn):
    raw = box(game_id=None)
    fake = _load(conn, [game()], {(GAME_DATE, "regular"): [raw]})
    diff = ingest_box_scores(conn, fake, [GAME_DATE], available_at=NOW)
    assert diff.inserted == 1
    assert conn.execute("SELECT game_id FROM player_game_stats").fetchone()["game_id"] == 7001


def test_lineups_fill_starter_for_2025_26_and_keep_false(conn):
    players = [
        stat_line(9001, minutes="30", pts=10),
        stat_line(9002, minutes="0", pts=0, first="Blair", last="One"),
    ]
    lineups = [
        {"game_id": 7001, "starter": True, "player": {"id": 9001}},
        {"game_id": 7001, "starter": False, "player": {"id": 9002}},
    ]
    fake = _load(conn, [game()], {(GAME_DATE, "regular"): [box(players_home=players)]})
    fake._lineups = lineups
    diff = ingest_box_scores(conn, fake, [GAME_DATE], available_at=NOW)
    assert diff.inserted == 2
    assert fake.lineup_calls == [(7001,)]
    rows = conn.execute(
        "SELECT player_id, starter FROM player_game_stats ORDER BY player_id"
    ).fetchall()
    assert rows == [
        {"player_id": 9001, "starter": True},
        {"player_id": 9002, "starter": False},
    ]


def test_pre_2025_26_games_leave_starter_null_and_skip_lineups(conn):
    fake = _load(conn, [game(season=2024)], {(GAME_DATE, "regular"): [box(season=2024)]})
    diff = ingest_box_scores(conn, fake, [GAME_DATE], available_at=NOW)
    assert diff.inserted == 1
    assert fake.lineup_calls == []
    assert conn.execute("SELECT starter FROM player_game_stats").fetchone()["starter"] is None


def test_missing_lineups_do_not_fail_the_ingest(conn):
    fake = _load(conn, [game()], {(GAME_DATE, "regular"): [box()]})
    fake._lineup_error = BdlApiError(404, "lineups are not posted")
    diff = ingest_box_scores(conn, fake, [GAME_DATE], available_at=NOW)
    assert diff.inserted == 1
    assert diff.rejected == 0
    assert conn.execute("SELECT starter FROM player_game_stats").fetchone()["starter"] is None


def test_championship_box_is_not_written(conn):
    cup = game(7002, ist_stage="Championship")
    boxes = {
        (GAME_DATE, "regular"): [box()],
        (GAME_DATE, "ist"): [box(7002, ist_stage="Championship")],
    }
    fake = FakeBdl(games={"ist": [cup], "regular": [game()]}, boxes=boxes)
    ingest_schedule(conn, fake, [GAME_DATE], available_at=NOW)
    diff = ingest_box_scores(conn, fake, [GAME_DATE], available_at=NOW)
    stored = conn.execute("SELECT game_id FROM player_game_stats").fetchall()
    ids = {row["game_id"] for row in stored}
    assert 7002 not in ids
    assert diff.inserted == 1


@pytest.mark.parametrize("status", ["4th Qtr", "Halftime", "7:00 pm ET", "Postponed", None])
def test_a_box_that_is_not_final_is_not_written(conn, status):
    live = {**box(players_home=[stat_line(minutes="31:00", pts=22)]), "status": status}
    fake = _load(conn, [game()], {(GAME_DATE, "regular"): [live]})
    diff = ingest_box_scores(conn, fake, [GAME_DATE], available_at=NOW)
    assert conn.execute("SELECT count(*) AS n FROM player_game_stats").fetchone()["n"] == 0
    assert diff.as_dict() == {
        "inserted": 0,
        "updated": 0,
        "unchanged": 0,
        "quarantined": 0,
        "rejected": 0,
        "unfinished": 1,
    }


@pytest.mark.parametrize("status", ["Final", "Final/OT"])
def test_a_late_game_is_written_by_the_first_run_after_it_ends(conn, status):
    late = {**box(players_home=[stat_line(minutes="31:00", pts=22)]), "status": "4th Qtr"}
    fake = _load(conn, [game()], {(GAME_DATE, "regular"): [late]})
    ingest_box_scores(conn, fake, [GAME_DATE], available_at=NOW)
    ended = {**box(players_home=[stat_line(minutes="36:00", pts=27)]), "status": status}
    fake._boxes[(GAME_DATE, "regular")] = [ended]
    second_run = datetime(2026, 1, 15, 19, 0, tzinfo=UTC)
    diff = ingest_box_scores(conn, fake, [GAME_DATE], available_at=second_run)
    assert (diff.inserted, diff.unfinished) == (1, 0)
    row = conn.execute("SELECT pts, available_at FROM player_game_stats").fetchone()
    assert row == {"pts": Decimal("27"), "available_at": second_run}
