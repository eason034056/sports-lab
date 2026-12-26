"""Regression coverage for the SPO-178 review probes."""

from __future__ import annotations

import os
from datetime import UTC, date, datetime
from pathlib import Path

import httpx
import pytest
from ingest.bdl_client import BdlApiError, BdlClient, BdlRetryExhausted
from ingest.box_scores import ingest_box_scores
from ingest.cli import main
from ingest.pipeline import run_daily
from ingest.schedule import LocalSchedulePublisher, ingest_schedule
from synthetic import GAME_DATE, NOW, FakeBdl, MemoryPublisher, box, game, stat_line, team

REPO_ROOT = Path(__file__).resolve().parents[3]
LATER = datetime(2026, 1, 15, 21, 0, tzinfo=UTC)


def _schedule_payload(generated_at: str = "2026-01-16T00:00:00+00:00") -> dict:
    return {"generated_at": generated_at, "games": []}


@pytest.mark.parametrize("retry_after", ["-1", "NaN", "Inf"])
def test_bad_retry_after_stays_inside_the_retry_loop(retry_after: str) -> None:
    """429 must end as BdlRetryExhausted, including a non-numeric delay."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, headers={"Retry-After": retry_after}, json={"message": "slow"})

    client = BdlClient(
        "probe-key",
        transport=httpx.MockTransport(handler),
        max_retries=1,
        backoff_base=0,
        backoff_cap=0,
    )
    with pytest.raises(BdlRetryExhausted):
        client.get("/v1/games", {})


def test_championship_box_without_stage_does_not_block_the_slate(conn: object) -> None:
    """Drop the championship and still publish the regular game on that date."""
    regular = game(7001)
    cup = game(7002, home=team(503, "ESQ", "East Squad"), away=team(504, "WSQ", "West Squad"))
    cup["season_type"] = "ist"
    cup["ist_stage"] = "Championship"
    championship_box = {
        "date": "2026-01-15",
        "season": 2025,
        "status": "Final",
        "postseason": False,
        "home_team": {
            "id": 503,
            "abbreviation": "ESQ",
            "full_name": "East Squad",
            "players": [
                stat_line(9003, minutes="20", pts=10, team_id=503, first="Cary", last="Cup")
            ],
        },
        "visitor_team": {
            "id": 504,
            "abbreviation": "WSQ",
            "full_name": "West Squad",
            "players": [],
        },
    }
    fake = FakeBdl(
        games={"regular": [regular], "ist": [cup]},
        boxes={
            (GAME_DATE, "regular"): [box()],
            (GAME_DATE, "ist"): [championship_box],
        },
    )
    publisher = MemoryPublisher()
    result = run_daily(conn, fake, publisher, now=NOW)
    assert result.diff.rejected == 0
    assert result.report.ok is True
    assert [item["game_id"] for item in publisher.payloads[0]["games"]] == [7001]
    stored = {
        row["game_id"]
        for row in conn.execute("SELECT game_id FROM games").fetchall()  # type: ignore[attr-defined]
    }
    assert stored == {7001}


def test_unstored_lookback_box_does_not_block_publish(conn: object) -> None:
    """Yesterday's unknown game must not stop today's schedule from publishing."""
    yesterday = date(2026, 1, 14)
    earlier = {
        "date": "2026-01-14",
        "season": 2025,
        "status": "Final",
        "home_team": {
            "id": 503,
            "abbreviation": "ESQ",
            "full_name": "East Squad",
            "players": [stat_line(9004, minutes="10", pts=2, first="Dana", last="Old")],
        },
        "visitor_team": {
            "id": 504,
            "abbreviation": "WSQ",
            "full_name": "West Squad",
            "players": [],
        },
    }
    fake = FakeBdl(
        games={"regular": [game()]},
        boxes={
            (GAME_DATE, "regular"): [box()],
            (yesterday, "regular"): [earlier],
        },
    )
    publisher = MemoryPublisher()
    result = run_daily(conn, fake, publisher, now=NOW)
    assert result.diff.rejected == 0
    assert result.report.ok is True
    assert publisher.payloads[0]["games"][0]["game_id"] == 7001


def test_lineup_404_keeps_the_starter_already_stored(conn: object) -> None:
    """A missing lineup response must not erase a starter flag from an earlier run."""
    day = GAME_DATE
    fake = FakeBdl(
        games={"regular": [game()]},
        boxes={(day, "regular"): [box(players_home=[stat_line(minutes="30", pts=10)])]},
        lineups=[{"game_id": 7001, "starter": True, "player": {"id": 9001}}],
    )
    ingest_schedule(conn, fake, [day], available_at=NOW)
    ingest_box_scores(conn, fake, [day], available_at=NOW)
    fake._lineups = []
    fake._lineup_error = BdlApiError(404, "lineups are not posted")
    ingest_box_scores(conn, fake, [day], available_at=LATER)
    row = conn.execute(  # type: ignore[attr-defined]
        "SELECT starter FROM player_game_stats WHERE player_id = 9001"
    ).fetchone()
    assert row["starter"] is True


def test_lineup_422_keeps_the_starter_already_stored(conn: object) -> None:
    """A 422 from lineups is the same as a 404: keep the stored starter."""
    day = GAME_DATE
    fake = FakeBdl(
        games={"regular": [game()]},
        boxes={(day, "regular"): [box(players_home=[stat_line(minutes="30", pts=10)])]},
        lineups=[{"game_id": 7001, "starter": False, "player": {"id": 9001}}],
    )
    ingest_schedule(conn, fake, [day], available_at=NOW)
    ingest_box_scores(conn, fake, [day], available_at=NOW)
    fake._lineup_error = BdlApiError(422, "lineups are not posted")
    ingest_box_scores(conn, fake, [day], available_at=LATER)
    row = conn.execute(  # type: ignore[attr-defined]
        "SELECT starter FROM player_game_stats WHERE player_id = 9001"
    ).fetchone()
    assert row["starter"] is False


def test_player_identity_updates_when_the_stat_hash_matches(conn: object) -> None:
    """Same minutes, points, and starter must still refresh the player row."""
    day = GAME_DATE
    lineups = [{"game_id": 7001, "starter": True, "player": {"id": 9001}}]
    fake = FakeBdl(
        games={"regular": [game()]},
        boxes={(day, "regular"): [box(players_home=[stat_line(minutes="30", pts=10)])]},
        lineups=lineups,
    )
    ingest_schedule(conn, fake, [day], available_at=NOW)
    ingest_box_scores(conn, fake, [day], available_at=NOW)
    fake._boxes[(day, "regular")] = [
        box(
            players_home=[
                stat_line(minutes="30", pts=10, first="Alexis", last="Zerone", team_id=502)
            ]
        )
    ]
    diff = ingest_box_scores(conn, fake, [day], available_at=LATER)
    player = conn.execute(  # type: ignore[attr-defined]
        "SELECT team_id, full_name FROM players WHERE player_id = 9001"
    ).fetchone()
    stored = conn.execute(  # type: ignore[attr-defined]
        "SELECT team_id FROM player_game_stats WHERE player_id = 9001"
    ).fetchone()
    assert diff.unchanged == 1
    assert stored["team_id"] == 501
    assert player == {"team_id": 502, "full_name": "Alexis Zerone"}


def test_failed_replace_keeps_the_previous_schedule_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed install of the new schedule must leave the previous bytes in place."""
    path = tmp_path / "schedule.json"
    original = '{"generated_at":"2026-01-15T17:00:00+00:00","games":[]}\n'
    path.write_text(original, encoding="utf-8")

    def boom(src: str, dst: str) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError, match="disk full"):
        LocalSchedulePublisher(path).publish(_schedule_payload())
    assert path.read_text(encoding="utf-8") == original
    leftovers = [item.name for item in tmp_path.iterdir() if item.name != "schedule.json"]
    assert leftovers == []


def test_publisher_refuses_a_path_inside_the_repository() -> None:
    """schedule.json must not be written into the git work tree."""
    path = REPO_ROOT / "_qa_probe_schedule.json"
    try:
        try:
            LocalSchedulePublisher(path).publish(_schedule_payload("2026-01-15T17:00:00+00:00"))
        except (OSError, RuntimeError, ValueError):
            assert not path.exists()
            return
        raise AssertionError("schedule publish wrote inside the repository")
    finally:
        path.unlink(missing_ok=True)


def test_publisher_refuses_dotdot_and_symlink_into_the_repository(tmp_path: Path) -> None:
    """A path that resolves into the work tree is refused before any file is created."""
    dotted = REPO_ROOT / "packages" / ".." / "_qa_probe_dotdot.json"
    target = REPO_ROOT / "_qa_probe_dotdot.json"
    link = tmp_path / "link.json"
    link.symlink_to(target)
    try:
        with pytest.raises((OSError, RuntimeError, ValueError)):
            LocalSchedulePublisher(dotted).publish(_schedule_payload())
        with pytest.raises((OSError, RuntimeError, ValueError)):
            LocalSchedulePublisher(link).publish(_schedule_payload())
        assert not target.exists()
    finally:
        target.unlink(missing_ok=True)
        link.unlink(missing_ok=True)


class _CommitFails:
    """Connection proxy whose commit always fails. Other calls use the real connection."""

    def __init__(self, inner: object) -> None:
        self._inner = inner

    def commit(self) -> None:
        raise RuntimeError("commit failed")

    def __getattr__(self, name: str) -> object:
        return getattr(self._inner, name)


def test_schedule_file_stays_put_when_commit_fails(conn: object, tmp_path: Path) -> None:
    """A commit failure must not leave a new schedule in place of the previous one."""
    path = tmp_path / "schedule.json"
    path.write_text("OLD\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="commit failed"):
        main(
            ["schedule", "--out", str(path)],
            env={},
            client=FakeBdl(games={"regular": [game()]}),
            connect=lambda: _CommitFails(conn),
            now=NOW,
            commit=True,
        )
    assert path.read_text(encoding="utf-8") == "OLD\n"


def test_bdl_mocks_are_loaded_from_fixture_files() -> None:
    """External API stand-ins must be fixture files, not inline response dicts."""
    tests = Path(__file__).resolve().parent
    synthetic = (tests / "support" / "synthetic.py").read_text(encoding="utf-8")
    assert (tests / "fixtures").is_dir()
    assert "fixtures" in synthetic
    assert '"home_team"' not in synthetic
    assert '"visitor_team"' not in synthetic
