"""Regressions for the six importer bugs found in the first QA pass.

Each test states the behavior the importer must keep. The synthetic Odds API
objects are loaded from ``fixtures/synthetic`` and then overridden. They are
not hand-typed response documents.
"""

from __future__ import annotations

import json
import shutil
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from odds_history.cli import main
from odds_history.importer import (
    PlayerCandidate,
    PropLineObservation,
    SnapshotParseError,
    import_snapshots,
    match_player_id,
    parse_snapshot,
)
from odds_history.median_builder import build_historical_medians

REPO = Path(__file__).resolve().parents[3]
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "synthetic"
TIP = datetime(2024, 11, 13, 0, 0, tzinfo=UTC)
EARLY = datetime(2024, 11, 12, 11, 0, tzinfo=UTC)
LATE = EARLY + timedelta(hours=1)


def _fixture(name: str) -> dict:
    """Load one synthetic Odds API shape. Callers mutate the copy."""
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _snapshot_payload(timestamp: str, commence: str) -> dict:
    """One historical snapshot whose API body is the fixture shape."""
    event = _fixture("event.json")
    event["id"] = "evt1"
    event["commence_time"] = commence
    event["home_team"] = "Boston Celtics"
    event["away_team"] = "New York Knicks"
    over = _fixture("outcome.json")
    over["description"] = "Jayson Tatum"
    under = _fixture("outcome.json")
    under["name"] = "Under"
    under["description"] = "Jayson Tatum"
    book = _fixture("bookmaker.json")
    book["key"] = "draftkings"
    book["title"] = "DraftKings"
    book["markets"] = [
        {
            "key": "player_points",
            "last_update": book["last_update"],
            "outcomes": [over, under],
        }
    ]
    event[_fixture("odds_shape.json")["vendors"]] = [book]
    return {
        "schema_version": 1,
        "season": "2024-25",
        "event_id": event["id"],
        "point": "12h",
        "requested_at": "2024-11-12T12:05:00Z",
        "visible_time": timestamp,
        "commence_time": commence,
        "body": {"timestamp": timestamp, "data": event},
    }


def _dotdot_into_repo(name: str) -> Path:
    """A ``/tmp/..`` path that still resolves inside this checkout.

    The prefix is the checkout root, so the same ``..`` case lands in the work
    tree on a developer machine and on a CI runner.
    """
    relative = (REPO / "docs" / name).relative_to("/")
    return Path("/tmp") / ".." / relative


def _write_snapshot(root: Path) -> None:
    payload = _snapshot_payload("2024-11-12T11:57:20Z", "2024-11-13T00:00:00Z")
    path = root / "basketball_nba" / "2024-25" / "evt1" / "T-12h.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


def _observation(vendor: str, line: str, seen: datetime) -> PropLineObservation:
    return PropLineObservation(
        season="2024-25",
        event_id="evt1",
        snapshot_point="12h",
        market="pts",
        vendor=vendor,
        vendor_key=vendor.casefold(),
        player_name="Jayson Tatum",
        line=Decimal(line),
        over_odds=-110,
        under_odds=-110,
        available_at=seen,
        observed_at=seen,
        bdl_overlap=True,
        game_id=1,
        player_id=2,
        commence_time=TIP,
    )


@pytest.mark.parametrize(
    ("odds_name", "stored_name"),
    [
        ("Luka Doncic", "Luka Dončić"),
        ("Nikola Jokic", "Nikola Jokić"),
        ("Dennis Schroder", "Dennis Schröder"),
        ("Kristaps Porzingis", "Kristaps Porziņģis"),
        ("Jose Alvarado", "José Alvarado"),
        ("Bogdan Bogdanovic", "Bogdan Bogdanović"),
    ],
)
def test_diacritics_match_the_same_player(odds_name: str, stored_name: str) -> None:
    """``Luka Doncic`` and ``Luka Dončić`` are one player, not a miss."""
    first, _, last = stored_name.partition(" ")
    found = match_player_id([PlayerCandidate(7, stored_name, first, last)], odds_name)
    assert found == 7


def test_snapshot_clock_after_tip_is_not_a_pregame_observation() -> None:
    """Odds taken after tip are not a 12h pre-game row."""
    payload = _snapshot_payload("2024-11-13T03:00:00Z", "2024-11-13T00:00:00Z")
    try:
        parsed = parse_snapshot(payload)
    except SnapshotParseError:
        return
    assert parsed.observations == ()


def test_median_available_at_is_not_earlier_than_the_quotes_in_the_line() -> None:
    """25.5 is knowable at the later quote, not at the earlier one."""
    medians = build_historical_medians(
        [
            _observation("DraftKings", "20.5", EARLY),
            _observation("FanDuel", "30.5", LATE),
        ]
    )
    assert len(medians) == 1
    assert medians[0].line == Decimal("25.5")
    assert medians[0].bdl_overlap_book_count == 2
    assert medians[0].available_at >= LATE


def test_s3_read_error_keeps_the_other_snapshots() -> None:
    """One unreadable key must not drop a snapshot that was already parsed."""
    raw = json.dumps(_snapshot_payload("2024-11-12T11:57:20Z", "2024-11-13T00:00:00Z")).encode()

    class _Body:
        def read(self) -> bytes:
            return raw

    class _Pages:
        def paginate(self, Bucket: str, Prefix: str):
            assert Bucket == "bucket"
            assert Prefix == "odds/"
            yield {
                "Contents": [
                    {"Key": "odds/a-good.json"},
                    {"Key": "odds/b-bad.json"},
                ]
            }

    class _Client:
        def get_paginator(self, name: str) -> _Pages:
            assert name == "list_objects_v2"
            return _Pages()

        def get_object(self, *, Bucket: str, Key: str) -> dict:
            if Key.endswith("b-bad.json"):
                raise OSError("unreadable object")
            return {"Body": _Body()}

    batch = import_snapshots("s3://bucket/odds/", s3_client=_Client())
    assert len(batch.observations) == 1
    assert batch.observations[0].vendor == "DraftKings"
    assert any("unreadable" in issue.message for issue in batch.issues)


def test_coverage_from_outside_the_work_tree_refuses_in_repo_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Symlinks, ``..``, and missing nested directories still count as inside."""
    _write_snapshot(tmp_path)
    monkeypatch.chdir("/tmp")
    link = Path("/tmp/qa-pr6-into-repo")
    nested_root = REPO / "qa-pr6-missing"
    targets = [
        REPO / "docs" / "qa-pr6-abs.json",
        _dotdot_into_repo("qa-pr6-rel.json"),
        nested_root / "nested" / "report.json",
        link / "qa-pr6-symlink.json",
    ]
    if link.is_symlink() or link.exists():
        link.unlink()
    link.symlink_to(REPO / "docs")
    codes: list[tuple[str, int, bool]] = []
    try:
        for target in targets:
            code = main(
                [
                    "coverage",
                    "--source",
                    str(tmp_path),
                    "--output",
                    str(target),
                    "--format",
                    "json",
                ]
            )
            codes.append((str(target), code, target.exists()))
        leaks = [item for item in codes if item[1] != 2 or item[2]]
        assert leaks == []
        assert not nested_root.exists()
    finally:
        for target in targets:
            if target.is_symlink():
                target.unlink()
            elif target.is_file():
                target.unlink()
        if link.is_symlink() or link.exists():
            link.unlink()
        if nested_root.exists() and not nested_root.is_symlink():
            shutil.rmtree(nested_root)
        for name in ("qa-pr6-abs.json", "qa-pr6-rel.json", "qa-pr6-symlink.json"):
            (REPO / "docs" / name).unlink(missing_ok=True)
