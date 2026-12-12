"""Coverage of imported snapshots by season, market, and snapshot point.

Reports are written outside the git work tree. A path inside a repository
raises ``RepoPathError`` and is not created. The check walks up from the
resolved output path, so a process started outside the checkout still refuses
a target that lands in a work tree.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from .books import normalize_name
from .importer import ImportBatch

_POINT_ORDER = {"12h": 0, "6h": 1, "3h": 2, "1h": 3}


class RepoPathError(ValueError):
    """The coverage report would be written inside the git work tree."""


@dataclass(frozen=True)
class CoverageCell:
    """Counts for one season, one canonical market, and one snapshot point."""

    season: str
    market: str
    snapshot_point: str
    event_count: int
    snapshot_count: int
    observation_rows: int
    unique_pairs: int
    pairs_with_bdl_overlap: int
    average_bdl_overlap_books: float | None
    median_bdl_overlap_books: float | None
    unmapped_events: int | None
    unmapped_players: int | None


@dataclass(frozen=True)
class CoverageReport:
    """The cells plus the event ids and player names that did not resolve."""

    resolution: str
    cells: tuple[CoverageCell, ...]
    unmapped_event_ids: tuple[str, ...]
    unmapped_player_names: tuple[str, ...]


def _mean(values: Sequence[int]) -> float:
    return sum(values) / len(values)


def _median(values: Sequence[int]) -> float:
    ordered = sorted(values)
    count = len(ordered)
    middle = count // 2
    if count % 2 == 1:
        return float(ordered[middle])
    return (ordered[middle - 1] + ordered[middle]) / 2


def build_coverage(batch: ImportBatch) -> CoverageReport:
    """Count events, rows, and BDL-overlap books for each season, market, and point.

    A pair is one event plus one player name inside that cell. The book count
    for a pair is the number of distinct overlap vendors. Pairs with only
    non-overlap books contribute zero. When no resolver ran, the unmapped
    counts are None.
    """
    buckets: dict[tuple[str, str, str], list] = {}
    for snapshot in batch.snapshots:
        for market in snapshot.markets:
            key = (snapshot.season, market, snapshot.snapshot_point)
            buckets.setdefault(key, []).append(snapshot)

    cells: list[CoverageCell] = []
    for season, market, point in sorted(buckets, key=_cell_sort):
        snapshots = buckets[(season, market, point)]
        observations = [
            row for snapshot in snapshots for row in snapshot.observations if row.market == market
        ]
        pairs: dict[tuple[str, str], set[str]] = {}
        for row in observations:
            pair = (row.event_id, normalize_name(row.player_name))
            vendors = pairs.setdefault(pair, set())
            if row.bdl_overlap:
                vendors.add(row.vendor)
        counts = [len(vendors) for vendors in pairs.values()]
        if batch.resolved:
            unmapped_events: int | None = len(
                {snapshot.event_id for snapshot in snapshots if snapshot.game_id is None}
            )
            unmapped_players = len(
                {
                    (row.event_id, normalize_name(row.player_name))
                    for row in observations
                    if row.game_id is not None and row.player_id is None
                }
            )
        else:
            unmapped_events = None
            unmapped_players = None
        cells.append(
            CoverageCell(
                season=season,
                market=market,
                snapshot_point=point,
                event_count=len({snapshot.event_id for snapshot in snapshots}),
                snapshot_count=len(snapshots),
                observation_rows=len(observations),
                unique_pairs=len(pairs),
                pairs_with_bdl_overlap=sum(1 for vendors in pairs.values() if vendors),
                average_bdl_overlap_books=_mean(counts) if counts else None,
                median_bdl_overlap_books=_median(counts) if counts else None,
                unmapped_events=unmapped_events,
                unmapped_players=unmapped_players,
            )
        )
    if batch.resolved:
        event_ids = tuple(sorted({row.event_id for row in batch.unmapped_events}))
        player_names = tuple(sorted({row.player_name for row in batch.unmapped_players}))
        resolution = "resolved"
    else:
        event_ids = ()
        player_names = ()
        resolution = "skipped"
    return CoverageReport(
        resolution=resolution,
        cells=tuple(cells),
        unmapped_event_ids=event_ids,
        unmapped_player_names=player_names,
    )


def _cell_sort(key: tuple[str, str, str]) -> tuple[str, int, str]:
    season, market, point = key
    return (season, _POINT_ORDER.get(point, 99), market)


def _cell_dict(cell: CoverageCell) -> dict[str, object]:
    return {
        "season": cell.season,
        "market": cell.market,
        "snapshot_point": cell.snapshot_point,
        "event_count": cell.event_count,
        "snapshot_count": cell.snapshot_count,
        "observation_rows": cell.observation_rows,
        "unique_pairs": cell.unique_pairs,
        "pairs_with_bdl_overlap": cell.pairs_with_bdl_overlap,
        "average_bdl_overlap_books": cell.average_bdl_overlap_books,
        "median_bdl_overlap_books": cell.median_bdl_overlap_books,
        "unmapped_events": cell.unmapped_events,
        "unmapped_players": cell.unmapped_players,
    }


def render_json(report: CoverageReport) -> str:
    """Serialize the report. Unmapped counts are JSON null when resolution was skipped."""
    payload = {
        "resolution": report.resolution,
        "cells": [_cell_dict(cell) for cell in report.cells],
        "unmapped_event_ids": list(report.unmapped_event_ids),
        "unmapped_player_names": list(report.unmapped_player_names),
    }
    return json.dumps(payload, indent=2) + "\n"


def render_markdown(report: CoverageReport) -> str:
    """A plain table of the same cells, for a report file outside the repo."""
    lines = [
        "# Historical odds coverage",
        "",
        f"Resolution: {report.resolution}",
        "",
        "| Season | Market | Point | Events | Snapshots | Rows | Pairs | Overlap pairs | "
        "Avg overlap books | Median overlap books | Unmapped events | Unmapped players |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for cell in report.cells:
        average = _blank(cell.average_bdl_overlap_books)
        median = _blank(cell.median_bdl_overlap_books)
        missing_events = _blank(cell.unmapped_events)
        missing_players = _blank(cell.unmapped_players)
        lines.append(
            f"| {cell.season} | {cell.market} | {cell.snapshot_point} | {cell.event_count} | "
            f"{cell.snapshot_count} | {cell.observation_rows} | {cell.unique_pairs} | "
            f"{cell.pairs_with_bdl_overlap} | {average} | {median} | "
            f"{missing_events} | {missing_players} |"
        )
    if report.unmapped_event_ids:
        lines.extend(["", "Unmapped events: " + ", ".join(report.unmapped_event_ids)])
    if report.unmapped_player_names:
        lines.extend(["", "Unmapped players: " + ", ".join(report.unmapped_player_names)])
    lines.append("")
    return "\n".join(lines)


def _blank(value: float | int | None) -> str:
    if value is None:
        return ""
    return str(value)


def find_repo_root(start: Path | None = None) -> Path | None:
    """Walk parents for a ``.git`` directory. None when this tree is not a checkout."""
    here = (start or Path.cwd()).resolve()
    return _git_checkout_containing(here)


def _git_checkout_containing(path: Path) -> Path | None:
    """Return the checkout that contains ``path``.

    ``path`` is resolved first, so symlinks and ``..`` are followed and a
    missing nested directory still walks through its real parents. None when
    no ancestor has a ``.git`` entry.
    """
    resolved = path.resolve()
    for candidate in (resolved, *resolved.parents):
        if (candidate / ".git").exists():
            return candidate
    return None


def _inside_repo(path: Path, repo_root: Path) -> bool:
    try:
        path.resolve().relative_to(repo_root.resolve())
    except ValueError:
        return False
    return True


def _targets(output: Path, fmt: str) -> list[tuple[Path, str]]:
    if fmt == "json":
        return [(output, "json")]
    if fmt == "markdown":
        return [(output, "markdown")]
    if output.suffix == ".md":
        return [(output.with_suffix(".json"), "json"), (output, "markdown")]
    if output.suffix == ".json":
        return [(output, "json"), (output.with_suffix(".md"), "markdown")]
    return [(Path(str(output) + ".json"), "json"), (Path(str(output) + ".md"), "markdown")]


def write_coverage(
    report: CoverageReport,
    output: Path,
    *,
    fmt: str = "both",
    repo_root: Path | None = None,
) -> list[Path]:
    """Write JSON, Markdown, or both. Refuse every path that sits inside a git checkout.

    The output path is resolved before the walk, so the current working
    directory does not decide. Nothing is written when any target is inside a
    repository. ``fmt`` is ``json``, ``markdown``, or ``both``.
    """
    targets = _targets(Path(output), fmt)
    for path, _kind in targets:
        inside = _git_checkout_containing(path) is not None
        if not inside and repo_root is not None and _inside_repo(path, repo_root):
            inside = True
        if inside:
            raise RepoPathError(
                f"refusing to write a coverage report inside the repository: {path}"
            )
    written: list[Path] = []
    for path, kind in targets:
        path.parent.mkdir(parents=True, exist_ok=True)
        text = render_json(report) if kind == "json" else render_markdown(report)
        path.write_text(text, encoding="utf-8")
        written.append(path)
    return written
