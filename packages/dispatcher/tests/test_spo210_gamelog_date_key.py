"""SPO-210: public game logs use the dateless latest key the Event page requests."""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from typing import Any

import pytest
from gamelog.teams import NBA_TEAMS
from test_daily_job import NOW, FakeConn, FakeS3

# 13:00 UTC on 16 Jan 2026 is 08:00 EST, so yesterday ET is 15 Jan 2026.
YESTERDAY_ET = "2026-01-15"
TODAY_ET = "2026-01-16"
LATEST_CACHE = "public, max-age=60"
REPO_ROOT = Path(__file__).resolve().parents[3]


def _frontend_gamelog_key(team: str) -> str:
    """S3 object key the site fetches for one club."""
    return f"data/v1/public/latest/gamelog/{team}.json"


def _stub_log_rows(monkeypatch: pytest.MonkeyPatch) -> list[date]:
    """Load no box scores. Return the last date each load asked for."""
    loaded_through: list[date] = []

    def fake_load_log_rows(conn: Any, through: date, *, as_of: datetime) -> list[Any]:
        loaded_through.append(through)
        return []

    monkeypatch.setattr("gamelog.query.load_log_rows", fake_load_log_rows)
    return loaded_through


def _publish(s3: FakeS3) -> int:
    from dispatcher.daily_job import publish_game_logs

    return publish_game_logs(FakeConn(), now=NOW, s3=s3, bucket="public-bucket")


def test_public_gamelog_key_is_dateless() -> None:
    """The shared helper names the mutable latest pointer, not a slate date."""
    from gamelog.publish import public_gamelog_key

    assert public_gamelog_key("POR") == "data/v1/public/latest/gamelog/POR.json"


def test_game_logs_are_written_to_dateless_latest_keys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Team logs land on latest/gamelog. Box scores still load through yesterday."""
    loaded_through = _stub_log_rows(monkeypatch)
    s3 = FakeS3()
    _publish(s3)

    keys = {str(call["Key"]) for call in s3.puts}
    for team in NBA_TEAMS:
        key = _frontend_gamelog_key(team)
        assert key in keys
        assert f"data/v1/public/gamelog/{TODAY_ET}/{team}.json" not in keys
        assert f"data/v1/public/gamelog/{YESTERDAY_ET}/{team}.json" not in keys
        call = next(item for item in s3.puts if item["Key"] == key)
        assert call["CacheControl"] == LATEST_CACHE
        assert "immutable" not in str(call["CacheControl"])
    assert loaded_through == [date.fromisoformat(YESTERDAY_ET)]


def test_published_gamelog_key_matches_frontend_latest_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Published S3 keys equal the Event page path with no date segment."""
    loaded_through = _stub_log_rows(monkeypatch)
    s3 = FakeS3()
    _publish(s3)

    event_route = (REPO_ROOT / "apps/web/src/components/event-route.tsx").read_text(
        encoding="utf-8"
    )
    paths = (REPO_ROOT / "apps/web/src/lib/paths.ts").read_text(encoding="utf-8")
    assert "loadGamelog(game.away_abbr)" in event_route
    assert "loadGamelog(game.home_abbr)" in event_route
    assert "`/data/v1/public/latest/gamelog/${team}.json`" in paths

    keys = {str(call["Key"]) for call in s3.puts}
    for team in ("POR", "NYK"):
        frontend_path = f"/data/v1/public/latest/gamelog/{team}.json"
        assert frontend_path.lstrip("/") in keys
    assert loaded_through == [date.fromisoformat(YESTERDAY_ET)]
