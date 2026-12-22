"""CLI subcommands stay injectable and publish only after checks pass."""

from __future__ import annotations

import json

from ingest.cli import build_parser, main
from synthetic import GAME_DATE, NOW, FakeBdl, MemoryPublisher, box, game, stat_line


def test_subcommands_parse():
    parser = build_parser()
    daily = parser.parse_args(["daily", "--out", "schedule.json", "--lookback-days", "3"])
    assert daily.command == "daily"
    assert daily.lookback_days == 3
    assert parser.parse_args(["box-scores"]).command == "box-scores"
    assert parser.parse_args(["check"]).command == "check"
    assert parser.parse_args(["schedule"]).command == "schedule"


def test_missing_key_exits_before_publish(tmp_path):
    path = tmp_path / "schedule.json"
    code = main(["schedule", "--out", str(path)], env={}, commit=False)
    assert code == 2
    assert not path.exists()


def test_daily_publishes_a_clean_slate(conn):
    fake = FakeBdl(games={"regular": [game()]}, boxes={(GAME_DATE, "regular"): [box()]})
    publisher = MemoryPublisher()
    code = main(
        ["daily"],
        env={},
        client=fake,
        connect=lambda: conn,
        publisher=publisher,
        now=NOW,
        commit=False,
    )
    assert code == 0
    assert len(publisher.payloads) == 1
    assert publisher.payloads[0]["games"][0]["game_id"] == 7001
    assert publisher.payloads[0]["games"][0]["game_date_et"] == "2026-01-15"
    row = conn.execute('SELECT "min" FROM player_game_stats').fetchone()
    assert row["min"] == 0
    assert row["min"] is not None


def test_daily_does_not_publish_when_a_stat_is_rejected(conn):
    fake = FakeBdl(
        games={"regular": [game()]},
        boxes={(GAME_DATE, "regular"): [box(players_home=[stat_line(minutes="NaN")])]},
    )
    publisher = MemoryPublisher()
    code = main(
        ["daily"],
        env={},
        client=fake,
        connect=lambda: conn,
        publisher=publisher,
        now=NOW,
        commit=False,
    )
    assert code == 1
    assert publisher.payloads == []


def test_schedule_can_write_a_local_file_and_s3(conn, tmp_path):
    fake = FakeBdl(games={"regular": [game()]})
    path = tmp_path / "schedule.json"

    class _S3:
        def __init__(self):
            self.calls = []

        def put_object(self, **kwargs):
            self.calls.append(kwargs)

    s3 = _S3()
    code = main(
        [
            "schedule",
            "--out",
            str(path),
            "--s3-bucket",
            "public-data",
            "--s3-key",
            "v1/schedule.json",
        ],
        env={},
        client=fake,
        connect=lambda: conn,
        s3_client=s3,
        now=NOW,
        commit=False,
    )
    assert code == 0
    body = json.loads(path.read_text(encoding="utf-8"))
    assert body["games"][0]["game_id"] == 7001
    assert s3.calls[0]["Bucket"] == "public-data"
    assert s3.calls[0]["Key"] == "v1/schedule.json"
    assert json.loads(s3.calls[0]["Body"])["games"][0]["stage"] == "regular"


def test_check_fails_when_preseason_is_stored(conn):
    conn.execute(
        """
        INSERT INTO teams (team_id, abbreviation, full_name)
        VALUES (501, 'NSQ', 'North Squad'), (502, 'SSQ', 'South Squad')
        """
    )
    conn.execute(
        """
        INSERT INTO games (
            game_id, season, season_type, tip_utc, status,
            home_team_id, away_team_id, available_at
        ) VALUES (7001, '2025-26', 'preseason', %s, 'Final', 501, 502, %s)
        """,
        (NOW, NOW),
    )
    code = main(["check"], env={}, client=FakeBdl(), connect=lambda: conn, now=NOW, commit=False)
    assert code == 1
