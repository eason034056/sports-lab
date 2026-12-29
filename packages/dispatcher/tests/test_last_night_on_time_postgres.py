"""The first daily run stores last night's games and publishes them in the same run."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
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


def _run(conn: Any, status: str, monkeypatch: pytest.MonkeyPatch) -> tuple[int, dict[str, Any]]:
    """Run the daily job with real ingest and game logs. Only the schedule sync is stubbed."""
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
    return code, json.loads(s3.objects["data/v1/public/latest/gamelog/BOS.json"])


def test_last_night_is_in_the_game_log_after_the_first_run(
    conn: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The run stamps and reads rows with one clock, so an equal stamp has to be visible."""
    _seed(conn)
    code, log = _run(conn, "Final", monkeypatch)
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
    code, log = _run(conn, "OT", monkeypatch)
    assert code == 0
    assert log["players"] == []
    assert "unfinished=1" in capsys.readouterr().out
