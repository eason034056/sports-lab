"""Schedule window, counting-game filter, and game upsert."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta

import pytest
from ingest.checks import CheckReport, DataQualityError, publish_schedule
from ingest.pipeline import run_daily
from ingest.schedule import (
    COUNTING_SEASON_TYPES,
    LocalSchedulePublisher,
    S3SchedulePublisher,
    counts_for_publish,
    fetch_schedule,
    game_date_et_from_tip,
    ingest_schedule,
    recent_game_dates,
    schedule_payload,
    schedule_window,
)
from synthetic import GAME_DATE, NOW, FakeBdl, MemoryPublisher, game, team


def test_window_is_today_and_tomorrow_in_eastern_time():
    # 04:30 UTC is still the previous Eastern date in January.
    now = datetime(2026, 1, 15, 4, 30, tzinfo=UTC)
    assert schedule_window(now) == (date(2026, 1, 14), date(2026, 1, 15))
    assert recent_game_dates(date(2026, 1, 15), 3) == [
        date(2026, 1, 13),
        date(2026, 1, 14),
        date(2026, 1, 15),
    ]


def test_game_date_follows_new_york_across_midnight_and_dst():
    winter = datetime(2026, 1, 15, 4, 30, tzinfo=UTC)
    after = datetime(2026, 1, 15, 5, 30, tzinfo=UTC)
    summer = datetime(2026, 7, 15, 3, 30, tzinfo=UTC)
    assert game_date_et_from_tip(winter) == date(2026, 1, 14)
    assert game_date_et_from_tip(after) == date(2026, 1, 15)
    assert game_date_et_from_tip(summer) == date(2026, 7, 14)


def test_filter_keeps_counting_games_and_drops_preseason_and_cup_final():
    assert counts_for_publish("regular", None) is True
    assert counts_for_publish("playin", None) is True
    assert counts_for_publish("playoffs", None) is True
    assert counts_for_publish("ist", "East Group A") is True
    assert counts_for_publish("ist", "West Quarterfinal") is True
    assert counts_for_publish("ist", "West Semifinal") is True
    assert counts_for_publish("ist", None) is True
    assert counts_for_publish("preseason", None) is False
    assert counts_for_publish("ist", "Championship") is False
    assert counts_for_publish("ist", " championship ") is False
    assert counts_for_publish("summer", None) is False
    assert "preseason" not in COUNTING_SEASON_TYPES


def test_fetch_requests_counting_types_only_and_drops_exclusions():
    preseason = game(7003)
    preseason["season_type"] = "preseason"
    missing_tip = game(7099)
    missing_tip["datetime"] = None
    payloads = {
        "regular": [game(7001), preseason, missing_tip],
        "ist": [
            game(7002, ist_stage="Championship"),
            game(7004, ist_stage="East Group A"),
            game(7007, ist_stage="West Semifinal"),
        ],
        "playin": [game(7005)],
        "playoffs": [game(7006, postseason=True)],
    }
    fake = FakeBdl(games=payloads)
    games, problems = fetch_schedule(fake, [GAME_DATE, date(2026, 1, 16)])
    assert {call[1] for call in fake.game_calls} == set(COUNTING_SEASON_TYPES)
    assert "preseason" not in {call[1] for call in fake.game_calls}
    assert {item.game_id for item in games} == {7001, 7004, 7005, 7006, 7007}
    assert any("7099" in item for item in problems)
    by_id = {item.game_id: item for item in games}
    assert by_id[7001].game_date_et == GAME_DATE
    assert by_id[7001].game_date_et.isoformat() != "1999-01-01"
    assert by_id[7004].stage == "East Group A"
    assert by_id[7004].season_type == "ist"
    assert by_id[7006].postseason is True
    assert by_id[7006].stage == "playoffs"
    assert by_id[7001].season == "2025-26"


def test_same_home_and_away_team_is_rejected():
    raw = game()
    raw["visitor_team"] = team()
    games, problems = fetch_schedule(FakeBdl(games={"regular": [raw]}), [GAME_DATE])
    assert games == []
    assert problems


def test_payload_schema_is_deterministic():
    games, problems = fetch_schedule(
        FakeBdl(games={"playoffs": [game(7006, postseason=True)], "regular": [game(7001)]}),
        [GAME_DATE],
    )
    assert problems == []
    payload = schedule_payload(games, NOW)
    assert list(payload) == ["generated_at", "games"]
    assert payload["generated_at"] == "2026-01-15T17:00:00+00:00"
    first = payload["games"][0]
    assert list(first) == [
        "game_id",
        "tip_utc",
        "game_date_et",
        "home_team",
        "away_team",
        "status",
        "postseason",
        "stage",
    ]
    assert first["home_team"]["abbreviation"] == "NSQ"
    assert first["away_team"]["full_name"] == "South Squad"
    encoded = json.dumps(payload, sort_keys=True)
    assert json.dumps(schedule_payload(list(reversed(games)), NOW), sort_keys=True) == encoded


def test_schedule_upsert_stores_teams_and_derives_eastern_date(conn):
    winter = game(7101, tip="2026-01-15T04:30:00Z")
    summer = game(
        7100,
        tip="2026-07-15T03:30:00Z",
        home=team(503, "ESQ", "East Squad"),
        away=team(504, "WSQ", "West Squad"),
    )
    fake = FakeBdl(games={"regular": [game(), winter, summer]})
    games, problems = ingest_schedule(conn, fake, [GAME_DATE], available_at=NOW)
    assert problems == []
    assert {item.game_id for item in games} == {7001, 7100, 7101}
    rows = conn.execute(
        "SELECT game_id, game_date_et, season, season_type FROM games ORDER BY game_id"
    ).fetchall()
    by_id = {row["game_id"]: row for row in rows}
    assert by_id[7001]["game_date_et"] == GAME_DATE
    assert by_id[7101]["game_date_et"] == date(2026, 1, 14)
    assert by_id[7100]["game_date_et"] == date(2026, 7, 14)
    assert by_id[7101]["game_date_et"] == game_date_et_from_tip(
        datetime(2026, 1, 15, 4, 30, tzinfo=UTC)
    )
    assert by_id[7001]["season"] == "2025-26"
    assert by_id[7001]["season_type"] == "regular"
    stored_team = conn.execute(
        "SELECT abbreviation, full_name FROM teams WHERE team_id = 501"
    ).fetchone()
    assert stored_team == {"abbreviation": "NSQ", "full_name": "North Squad"}


def test_preseason_and_championship_rows_are_not_stored(conn):
    preseason = game(7003)
    preseason["season_type"] = "preseason"
    fake = FakeBdl(
        games={
            "regular": [game(7001), preseason],
            "ist": [game(7002, ist_stage="Championship"), game(7004, ist_stage="East Group A")],
        }
    )
    games, _problems = ingest_schedule(conn, fake, [GAME_DATE], available_at=NOW)
    stored = {row["game_id"] for row in conn.execute("SELECT game_id FROM games").fetchall()}
    assert stored == {7001, 7004}
    assert {item.game_id for item in games} == stored


def test_tip_change_cascades_the_stored_stat_date(conn):
    from ingest.box_scores import ingest_box_scores
    from synthetic import box

    day = GAME_DATE
    fake = FakeBdl(
        games={"regular": [game()]},
        boxes={(day, "regular"): [box()]},
    )
    ingest_schedule(conn, fake, [day], available_at=NOW)
    first = ingest_box_scores(conn, fake, [day], available_at=NOW)
    assert first.inserted == 1
    moved = game(tip="2026-01-16T05:30:00Z")
    ingest_schedule(conn, FakeBdl(games={"regular": [moved]}), [day], available_at=NOW)
    stat = conn.execute(
        "SELECT game_date_et FROM player_game_stats WHERE game_id = 7001 AND player_id = 9001"
    ).fetchone()
    game_row = conn.execute("SELECT game_date_et FROM games WHERE game_id = 7001").fetchone()
    assert game_row["game_date_et"].isoformat() == "2026-01-16"
    assert stat["game_date_et"].isoformat() == "2026-01-16"


def test_missing_tip_blocks_publish(conn):
    raw = game(7099)
    raw["datetime"] = None
    publisher = MemoryPublisher()
    with pytest.raises(DataQualityError):
        run_daily(conn, FakeBdl(games={"regular": [raw]}), publisher, now=NOW)
    assert publisher.payloads == []


def test_schedule_upsert_keeps_the_earlier_available_at(conn):
    """A later re-sync keeps the earlier games.available_at; an earlier stamp may move it back."""
    fake = FakeBdl(games={"regular": [game()]})
    first = NOW
    later = NOW + timedelta(hours=6)
    earlier = NOW - timedelta(hours=3)
    ingest_schedule(conn, fake, [GAME_DATE], available_at=first)
    ingest_schedule(conn, fake, [GAME_DATE], available_at=later)
    stored = conn.execute("SELECT available_at FROM games WHERE game_id = 7001").fetchone()
    assert stored["available_at"] == first
    ingest_schedule(conn, fake, [GAME_DATE], available_at=earlier)
    stored = conn.execute("SELECT available_at FROM games WHERE game_id = 7001").fetchone()
    assert stored["available_at"] == earlier


def test_local_and_s3_publishers_write_the_payload(tmp_path):
    payload = {"generated_at": "2026-01-15T17:00:00+00:00", "games": []}
    path = tmp_path / "nested" / "schedule.json"
    LocalSchedulePublisher(path).publish(payload)
    text = path.read_text(encoding="utf-8")
    assert json.loads(text) == payload
    assert text.index('"games"') < text.index('"generated_at"')

    class _S3:
        def __init__(self):
            self.kwargs = None

        def put_object(self, **kwargs):
            self.kwargs = kwargs

    s3 = _S3()
    S3SchedulePublisher(s3, "public-data", "schedule.json").publish(payload)
    assert s3.kwargs["Bucket"] == "public-data"
    assert s3.kwargs["Key"] == "schedule.json"
    assert s3.kwargs["ContentType"] == "application/json"
    assert json.loads(s3.kwargs["Body"]) == payload


def test_publish_schedule_refuses_a_failed_report():
    report = CheckReport(
        ok=False,
        duplicate_player_dates=0,
        quarantine_count=0,
        non_finite_stats=0,
        violations=("game 7002 stage Championship is not a counting game",),
    )
    publisher = MemoryPublisher()
    with pytest.raises(DataQualityError):
        publish_schedule(publisher, {"generated_at": NOW.isoformat(), "games": []}, report)
    assert publisher.payloads == []
