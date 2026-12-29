"""Write the public prediction JSON, with ``latest/slate.json`` last.

Every file lands at the path CloudFront serves. A failed daily check writes
nothing.
"""

from __future__ import annotations

import os
import tempfile
from collections.abc import Collection
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from gamelog.paths import ensure_outside_repository
from gamelog.publish import dumps
from ingest.checks import run_checks

from publish.build import Publication, build_publication
from publish.query import load_check_games
from publish.schema import validate_game_point, validate_gate, validate_slate

LATEST_CACHE_CONTROL = "public, max-age=60"
SLATE_CACHE_CONTROL = "public, max-age=60"
GAME_CACHE_CONTROL = "public, max-age=31536000, immutable"
CONTENT_TYPE = "application/json"


class DataCheckError(RuntimeError):
    """The daily data check failed. Latest must stay where it is."""


def check_payload(conn: Any, now: datetime) -> dict[str, Any]:
    """Build the schedule-shaped payload ``run_checks`` expects."""
    games = []
    for row in load_check_games(conn):
        tip = row["tip_utc"]
        date_et = row["game_date_et"]
        games.append(
            {
                "game_id": row["game_id"],
                "tip_utc": tip.isoformat() if hasattr(tip, "isoformat") else str(tip),
                "game_date_et": date_et.isoformat()
                if hasattr(date_et, "isoformat")
                else str(date_et),
                "season_type": row["season_type"],
                "stage": row["season_type"],
                "status": row["status"],
            }
        )
    return {"generated_at": now.astimezone(UTC).isoformat(), "games": games}


def run_daily_check(conn: Any, now: datetime) -> None:
    """Raise ``DataCheckError`` when the daily check fails."""
    report = run_checks(conn, check_payload(conn, now))
    if not report.ok:
        raise DataCheckError(report.summary())


class LocalDirectoryTarget:
    """Write a local tree that mirrors ``/data/v1``."""

    def __init__(self, output_dir: Path) -> None:
        self.output_dir = Path(output_dir)

    def publish(self, publication: Publication) -> None:
        """Validate, write the dated and per-game files, then swap latest."""
        _validate(publication)
        root = ensure_outside_repository(self.output_dir) / "data" / "v1"
        public = root / "public"
        for date_et, slate in publication.slates.items():
            _atomic_write(public / "slates" / f"{date_et}.json", dumps(slate))
        for (game_id, point), document in publication.games.items():
            text = dumps(document)
            _write_immutable(public / "games" / game_id / f"{point}.json", text)
            _atomic_write(public / "latest" / "games" / game_id / f"{point}.json", text)
        if publication.gate is not None:
            _atomic_write(public / "gate.json", dumps(publication.gate))
        (root / "pro").mkdir(parents=True, exist_ok=True)
        _atomic_write(public / "latest" / "slate.json", dumps(publication.latest))


def publish_predictions(
    conn: Any,
    output_dir: Path,
    *,
    now: datetime,
    game_ids: Collection[int] | None = None,
) -> Publication:
    """Check, build, and publish. A failed check leaves latest untouched.

    ``game_ids`` limits the files as ``build_publication`` describes.
    """
    run_daily_check(conn, now)
    publication = build_publication(conn, now=now, game_ids=game_ids)
    LocalDirectoryTarget(output_dir).publish(publication)
    return publication


def _validate(publication: Publication) -> None:
    for slate in publication.slates.values():
        validate_slate(slate)
    validate_slate(publication.latest)
    for document in publication.games.values():
        validate_game_point(document)
    if publication.gate is not None:
        validate_gate(publication.gate)


def _write_immutable(path: Path, text: str) -> None:
    """Write ``path`` only when it does not already exist.

    CloudFront caches ``/data/v1/public/games/*`` as immutable. A later line
    fill must not change bytes already published at that URL.
    """
    if path.is_file():
        return
    _atomic_write(path, text)


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".publish-", suffix=".tmp", dir=path.parent)
    temp_path = Path(temporary)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, path)
    except Exception:
        temp_path.unlink(missing_ok=True)
        raise
