"""SPO-210: public game logs use the dateless latest key the Event page requests."""

from __future__ import annotations

import json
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
    ) -> None:
        del conn, now, version
        _write_slate_tree(Path(output_dir), date_et)

    def fake_load_log_rows(conn: Any, through: date, *, as_of: datetime) -> list[Any]:
        del conn, as_of
        loaded_through.append(through)
        return []

    monkeypatch.setattr("publish.publish.publish_predictions", fake_publish_predictions)
    monkeypatch.setattr("gamelog.query.load_log_rows", fake_load_log_rows)


def _publish(s3: FakeS3) -> int:
    from dispatcher.daily_job import _publish_public

    return _publish_public(
        FakeConn(),
        now=NOW,
        s3=s3,
        bucket="public-bucket",
        models_bucket="models-bucket",
    )


def test_public_gamelog_key_is_dateless() -> None:
    """The shared helper names the mutable latest pointer, not a slate date."""
    from gamelog.publish import public_gamelog_key

    assert public_gamelog_key("POR") == "data/v1/public/latest/gamelog/POR.json"


def test_publish_public_writes_dateless_latest_gamelog_keys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Team logs land on latest/gamelog. Box scores still load through yesterday."""
    loaded_through: list[date] = []
    _stub_published_slate(monkeypatch, TODAY_ET, loaded_through)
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


def test_publish_public_keeps_the_same_key_when_slate_date_is_not_today(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A next-day slate still publishes logs under the dateless latest key."""
    loaded_through: list[date] = []
    _stub_published_slate(monkeypatch, "2026-01-17", loaded_through)
    s3 = FakeS3()
    _publish(s3)

    keys = {str(call["Key"]) for call in s3.puts}
    for team in NBA_TEAMS:
        assert _frontend_gamelog_key(team) in keys
        assert f"data/v1/public/gamelog/2026-01-17/{team}.json" not in keys
    assert loaded_through == [date.fromisoformat(YESTERDAY_ET)]


def test_skipped_predictions_still_publish_dateless_gamelogs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No active predictions still publishes logs under latest/gamelog."""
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

    def fake_load_log_rows(conn: Any, through: date, *, as_of: datetime) -> list[Any]:
        del conn, as_of
        loaded_through.append(through)
        return []

    monkeypatch.setattr("publish.publish.publish_predictions", fake_publish_predictions)
    monkeypatch.setattr("gamelog.query.load_log_rows", fake_load_log_rows)
    s3 = FakeS3()
    _publish(s3)

    keys = {str(call["Key"]) for call in s3.puts}
    for team in NBA_TEAMS:
        key = _frontend_gamelog_key(team)
        assert key in keys
        call = next(item for item in s3.puts if item["Key"] == key)
        assert call["CacheControl"] == LATEST_CACHE
    assert loaded_through == [date.fromisoformat(YESTERDAY_ET)]


def test_published_gamelog_key_matches_frontend_latest_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Published S3 keys equal the Event page path with no date segment."""
    loaded_through: list[date] = []
    _stub_published_slate(monkeypatch, TODAY_ET, loaded_through)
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
