"""Coverage is season x market x snapshot point, and the report stays outside the repo."""

from __future__ import annotations

import json
from pathlib import Path

from builders import MapResolver, bookmaker, envelope, market, ou, write_snapshot
from odds_history.coverage import RepoPathError, build_coverage, write_coverage
from odds_history.importer import import_snapshots

REPO = Path(__file__).resolve().parents[3]


def _tree(root: Path) -> None:
    write_snapshot(
        root,
        envelope(
            [
                bookmaker(
                    "draftkings",
                    "DraftKings",
                    [
                        market("player_points", ou("Jayson Tatum", 25.5, -110, -110)),
                        market("player_threes", ou("Jayson Tatum", 3.5, -110, -110)),
                    ],
                ),
                bookmaker(
                    "fanduel",
                    "FanDuel",
                    [market("player_points", ou("Jayson Tatum", 25.5, -110, -110))],
                ),
                bookmaker(
                    "betmgm",
                    "BetMGM",
                    [market("player_points", ou("Jalen Brunson", 8.5, -110, -110))],
                ),
            ],
            event_id="evt1",
        ),
        season="2024-25",
        event_id="evt1",
        filename="T-12h.json",
    )
    write_snapshot(
        root,
        envelope(
            [
                bookmaker(
                    "draftkings",
                    "DraftKings",
                    [market("player_points", ou("Jayson Tatum", 24.5, -110, -110))],
                )
            ],
            event_id="evt2",
            timestamp="2024-11-12T10:00:00Z",
        ),
        season="2024-25",
        event_id="evt2",
        filename="T-12h.json",
    )
    write_snapshot(
        root,
        envelope([], event_id="evt1", point="6h", markets_requested=["player_points"], data=None),
        season="2024-25",
        event_id="evt1",
        filename="T-6h.json",
    )


def test_coverage_breaks_down_season_market_and_point(tmp_path: Path) -> None:
    """Book counts are per player-game pair. An unresolved event is not an unresolved player."""
    _tree(tmp_path)
    batch = import_snapshots(
        tmp_path,
        MapResolver({"evt1": 100}, {"Jayson Tatum": 10, "Jalen Brunson": 20}),
    )
    report = build_coverage(batch)
    assert report.resolution == "resolved"
    cells = {(cell.season, cell.market, cell.snapshot_point): cell for cell in report.cells}
    pts = cells[("2024-25", "pts", "12h")]
    assert pts.event_count == 2
    assert pts.snapshot_count == 2
    assert pts.observation_rows == 4
    assert pts.unique_pairs == 3
    assert pts.pairs_with_bdl_overlap == 2
    assert pts.average_bdl_overlap_books == 1.0
    assert pts.median_bdl_overlap_books == 1.0
    assert pts.unmapped_events == 1
    assert pts.unmapped_players == 0
    threes = cells[("2024-25", "fg3m", "12h")]
    assert threes.observation_rows == 1
    assert threes.unique_pairs == 1
    assert threes.pairs_with_bdl_overlap == 1
    empty = cells[("2024-25", "pts", "6h")]
    assert empty.snapshot_count == 1
    assert empty.observation_rows == 0
    assert empty.unique_pairs == 0
    assert empty.average_bdl_overlap_books is None
    assert empty.median_bdl_overlap_books is None
    assert report.unmapped_event_ids == ("evt2",)
    assert report.unmapped_player_names == ()


def test_skipped_resolution_leaves_unmapped_counts_blank(tmp_path: Path) -> None:
    write_snapshot(
        tmp_path,
        envelope(
            [
                bookmaker(
                    "draftkings",
                    "DraftKings",
                    [market("player_points", ou("Jayson Tatum", 25.5, -110, -110))],
                )
            ]
        ),
        season="2024-25",
        event_id="evt1",
        filename="T-1h.json",
    )
    report = build_coverage(import_snapshots(tmp_path))
    assert report.resolution == "skipped"
    assert report.cells[0].unmapped_events is None
    assert report.cells[0].observation_rows == 1


def test_write_coverage_refuses_a_path_inside_the_repo(tmp_path: Path) -> None:
    """Reports go to tmp or workspace. A path inside this repo is not written."""
    write_snapshot(
        tmp_path,
        envelope(
            [
                bookmaker(
                    "draftkings",
                    "DraftKings",
                    [market("player_points", ou("Jayson Tatum", 25.5, -110, -110))],
                )
            ]
        ),
        season="2024-25",
        event_id="evt1",
        filename="T-12h.json",
    )
    report = build_coverage(import_snapshots(tmp_path))
    blocked = REPO / "docs" / "spo180-coverage.json"
    try:
        with __import__("pytest").raises(RepoPathError):
            write_coverage(report, blocked, fmt="both", repo_root=REPO)
        assert not blocked.exists()
        assert not blocked.with_suffix(".md").exists()
        written = write_coverage(report, tmp_path / "report.json", fmt="both", repo_root=REPO)
        assert (tmp_path / "report.json").is_file()
        assert (tmp_path / "report.md").is_file()
        payload = json.loads((tmp_path / "report.json").read_text())
        assert payload["cells"][0]["market"] == "pts"
        assert "2024-25" in (tmp_path / "report.md").read_text()
        assert "pts" in (tmp_path / "report.md").read_text()
        assert set(written) == {tmp_path / "report.json", tmp_path / "report.md"}
    finally:
        blocked.unlink(missing_ok=True)
        blocked.with_suffix(".md").unlink(missing_ok=True)
