"""SPO-210: public game logs use the slate date key the Event page requests."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from gamelog.teams import NBA_TEAMS
from test_daily_job import NOW, FakeConn, FakeS3

# 13:00 UTC on 16 Jan 2026 is 08:00 EST, so today ET is 16 Jan and yesterday is 15 Jan.
TODAY_ET = "2026-01-16"
YESTERDAY_ET = "2026-01-15"
NEXT_SLATE_ET = "2026-01-17"
REPO_ROOT = Path(__file__).resolve().parents[3]


def _frontend_gamelog_key(date_et: str, team: str) -> str:
    """S3 object key the site fetches for one club on ``slate.date_et``."""
    return f"data/v1/public/gamelog/{date_et}/{team}.json"


def _write_slate_tree(output_dir: Path, date_et: str) -> None:
    slate = json.dumps({"date_et": date_et, "slate": "latest"}).encode("utf-8") + b"\n"
    files = {
        "data/v1/public/latest/slate.json": slate,
        f"data/v1/public/slates/{date_et}.json": slate,
        "manifest.json": b'{"version":"v1"}\n',
    }
    for relative, body in files.items():
        path = output_dir / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)


class _Publication:
    def __init__(self, date_et: str) -> None:
        self.date_et = date_et


def _stub_published_slate(
    monkeypatch: pytest.MonkeyPatch,
    date_et: str,
    loaded_through: list[date],
) -> None:
    def fake_publish_predictions(
        conn: Any,
        output_dir: Path,
        *,
        now: datetime,
        version: str | None = None,
    ) -> _Publication:
        del conn, now, version
        _write_slate_tree(Path(output_dir), date_et)
        return _Publication(date_et)

    def fake_load_log_rows(conn: Any, through: date) -> list[Any]:
        del conn
        loaded_through.append(through)
        return []

    monkeypatch.setattr("publish.publish.publish_predictions", fake_publish_predictions)
    monkeypatch.setattr("gamelog.query.load_log_rows", fake_load_log_rows)


def _publish(monkeypatch: pytest.MonkeyPatch, s3: FakeS3) -> int:
    from dispatcher.daily_job import _publish_public

    return _publish_public(
        FakeConn(),
        now=NOW,
        s3=s3,
        bucket="public-bucket",
        models_bucket="models-bucket",
    )


def test_today_et_is_the_eastern_calendar_date() -> None:
    """The fallback publish date is today in America/New_York, not yesterday."""
    from dispatcher.daily_job import today_et

    assert today_et(NOW).isoformat() == TODAY_ET
    late = datetime(2026, 1, 16, 3, 0, tzinfo=UTC)  # 15 Jan 22:00 EST
    assert today_et(late).isoformat() == "2026-01-15"


def test_publish_public_writes_gamelogs_under_slate_date_et(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Team logs land on slate.date_et. Box scores still load through yesterday."""
    loaded_through: list[date] = []
    _stub_published_slate(monkeypatch, TODAY_ET, loaded_through)
    s3 = FakeS3()
    _publish(monkeypatch, s3)

    keys = {str(call["Key"]) for call in s3.puts}
    for team in NBA_TEAMS:
        assert _frontend_gamelog_key(TODAY_ET, team) in keys
        assert _frontend_gamelog_key(YESTERDAY_ET, team) not in keys
    assert loaded_through == [date.fromisoformat(YESTERDAY_ET)]


def test_publish_public_uses_published_slate_date_when_latest_is_not_today(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When latest slate.date_et is the next game day, logs use that date key."""
    loaded_through: list[date] = []
    _stub_published_slate(monkeypatch, NEXT_SLATE_ET, loaded_through)
    s3 = FakeS3()
    _publish(monkeypatch, s3)

    keys = {str(call["Key"]) for call in s3.puts}
    for team in NBA_TEAMS:
        assert _frontend_gamelog_key(NEXT_SLATE_ET, team) in keys
        assert _frontend_gamelog_key(TODAY_ET, team) not in keys
        assert _frontend_gamelog_key(YESTERDAY_ET, team) not in keys
    assert loaded_through == [date.fromisoformat(YESTERDAY_ET)]


def test_skipped_predictions_publish_gamelogs_under_today_et(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No active predictions still publishes logs under today_et, not yesterday."""
    loaded_through: list[date] = []

    def fake_publish_predictions(
        conn: Any,
        output_dir: Path,
        *,
        now: datetime,
        version: str | None = None,
    ) -> None:
        del conn, output_dir, now, version
        raise ValueError("no active prediction rows to publish")

    def fake_load_log_rows(conn: Any, through: date) -> list[Any]:
        del conn
        loaded_through.append(through)
        return []

    monkeypatch.setattr("publish.publish.publish_predictions", fake_publish_predictions)
    monkeypatch.setattr("gamelog.query.load_log_rows", fake_load_log_rows)
    s3 = FakeS3()
    _publish(monkeypatch, s3)

    keys = {str(call["Key"]) for call in s3.puts}
    for team in NBA_TEAMS:
        assert _frontend_gamelog_key(TODAY_ET, team) in keys
        assert _frontend_gamelog_key(YESTERDAY_ET, team) not in keys
    assert loaded_through == [date.fromisoformat(YESTERDAY_ET)]


def test_published_gamelog_key_matches_frontend_slate_date_et(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Published S3 keys equal the Event page path for the published slate.date_et."""
    loaded_through: list[date] = []
    _stub_published_slate(monkeypatch, TODAY_ET, loaded_through)
    s3 = FakeS3()
    _publish(monkeypatch, s3)

    event_route = (REPO_ROOT / "apps/web/src/components/event-route.tsx").read_text(
        encoding="utf-8"
    )
    paths = (REPO_ROOT / "apps/web/src/lib/paths.ts").read_text(encoding="utf-8")
    assert "loadGamelog(slate.date_et, game.away_abbr)" in event_route
    assert "loadGamelog(slate.date_et, game.home_abbr)" in event_route
    assert "`/data/v1/public/gamelog/${through}/${team}.json`" in paths

    keys = {str(call["Key"]) for call in s3.puts}
    for team in ("POR", "NYK"):
        frontend_path = f"/data/v1/public/gamelog/{TODAY_ET}/{team}.json"
        published_key = frontend_path.lstrip("/")
        assert published_key in keys
        assert f"data/v1/public/gamelog/{YESTERDAY_ET}/{team}.json" not in keys
    assert loaded_through == [date.fromisoformat(YESTERDAY_ET)]
