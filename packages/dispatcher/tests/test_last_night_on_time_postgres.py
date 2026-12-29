"""The first daily run stores last night's games, then publishes and grades them."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from dispatcher import daily_job
from synthetic import FakeBdl, box, stat_line, team
from test_daily_job import FakeS3, _env

FIRST_RUN = datetime(2026, 1, 16, 6, 45, 9, tzinfo=UTC)
LAST_NIGHT = date(2026, 1, 15)
LAST_NIGHT_TIP = datetime(2026, 1, 16, 0, 0, tzinfo=UTC)
BOS = team(501, "BOS", "Boston")
NYK = team(502, "NYK", "New York")


def _seed(conn: Any) -> None:
    conn.execute(
        "INSERT INTO teams (team_id, abbreviation, full_name)"
        " VALUES (501, 'BOS', 'Boston'), (502, 'NYK', 'New York')"
    )
    conn.execute(
        """
        INSERT INTO games (
            game_id, season, season_type, tip_utc, status,
            home_team_id, away_team_id, available_at
        ) VALUES (7001, '2025-26', 'regular', %s, 'Final', 501, 502, %s)
        """,
        (LAST_NIGHT_TIP, FIRST_RUN),
    )


def _predict_an_over(conn: Any) -> None:
    """Store a pick on Casey North over 24.5 points, priced at even money."""
    clock = LAST_NIGHT_TIP - timedelta(hours=1)
    conn.execute(
        """
        INSERT INTO players (player_id, first_name, last_name, full_name, team_id)
        VALUES (9001, 'Casey', 'North', 'Casey North', 501)
        """
    )
    conn.execute(
        """
        INSERT INTO model_versions (
            version, market, family, trained_through, code_sha, feature_hash,
            metrics, s3_uri, status
        ) VALUES (
            'live:pts:holdout', 'pts', 'lightgbm', '2025-06-30', 'a', 'b', '{}', 's3://m', 'live'
        )
        """
    )
    conn.execute(
        """
        INSERT INTO prediction_snapshots (
            game_id, player_id, market, snapshot_point, tip_utc, as_of,
            model_version, prediction, line, edge, status
        ) VALUES (7001, 9001, 'pts', '1h', %s, %s, 'live:pts:holdout', 26, 24.5, 1.5, 'active')
        """,
        (LAST_NIGHT_TIP, clock),
    )
    conn.execute(
        """
        INSERT INTO odds_median (
            game_id, player_id, market, snapshot_point, tip_utc,
            line, book_count, bdl_overlap_book_count, vendors, available_at
        ) VALUES (7001, 9001, 'pts', '1h', %s, 24.5, 1, 1, ARRAY['draftkings'], %s)
        """,
        (LAST_NIGHT_TIP, clock),
    )
    conn.execute(
        """
        INSERT INTO prop_line_observations (
            game_id, player_id, market, vendor, line, tip_utc, snapshot_point,
            observed_at, over_odds, under_odds, market_type, available_at
        ) VALUES (
            7001, 9001, 'pts', 'draftkings', 24.5, %s, '1h', %s, 100, -120, 'over_under', %s
        )
        """,
        (LAST_NIGHT_TIP, clock, clock),
    )


def _run(conn: Any, status: str, monkeypatch: pytest.MonkeyPatch) -> tuple[int, FakeS3]:
    """Run the daily job with everything real except the schedule sync and the site check."""
    monkeypatch.setattr(daily_job, "live_model_count", lambda conn: 1)
    played = box(
        on=LAST_NIGHT.isoformat(),
        home=BOS,
        away=NYK,
        players_home=[stat_line(minutes="36:00", pts=27, first="Casey", last="North")],
    )
    client = FakeBdl(boxes={(LAST_NIGHT, "regular"): [{**played, "status": status}]})
    s3 = FakeS3()
    code = daily_job.run_from_environment(
        _env(),
        conn=conn,
        client=client,
        s3=s3,
        now=FIRST_RUN,
        sync_schedule=lambda *args, **kwargs: 1,
        verify=lambda site_url: True,
    )
    return code, s3


def _celtics_log(s3: FakeS3) -> dict[str, Any]:
    return json.loads(s3.objects["data/v1/public/latest/gamelog/BOS.json"])


def test_last_night_is_in_the_game_log_after_the_first_run(
    conn: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The run stamps and reads rows with one clock, so an equal stamp has to be visible."""
    _seed(conn)
    code, s3 = _run(conn, "Final", monkeypatch)
    log = _celtics_log(s3)
    assert code == 0
    assert log["through"] == "2026-01-15"
    [player] = log["players"]
    [played] = player["games"]
    assert (played["date_et"], played["stats"]["pts"]) == ("2026-01-15", 27)


def test_a_game_still_in_overtime_is_reported_and_left_out(
    conn: Any, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An unfinished game is not a failure. The second run picks it up."""
    _seed(conn)
    code, s3 = _run(conn, "OT", monkeypatch)
    log = _celtics_log(s3)
    assert code == 0
    assert log["players"] == []
    assert "unfinished=1" in capsys.readouterr().out


def test_last_night_is_graded_in_the_private_report_after_the_first_run(
    conn: Any, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _seed(conn)
    _predict_an_over(conn)
    code, s3 = _run(conn, "Final", monkeypatch)
    assert code == 0
    [put] = [put for put in s3.puts if put["Bucket"] == _env()["SCHEDULE_BUCKET"]]
    assert put["Key"] == "reports/forward-test/2025-26.json"
    report = json.loads(put["Body"])
    assert report["through"] == "2026-01-15"
    [model] = report["models"]
    assert model["model"] == "live"
    [day] = model["days"]
    assert (day["date"], day["bets"], day["roi"]) == ("2026-01-15", 1, 1.0)
    assert "report model=live days=1 bets=1 roi=1.0" in capsys.readouterr().out
