"""Write versioned prediction JSON, then swap the latest pointer.

Data files land under ``v/<version>/`` first. Public copies follow. The
``latest/slate.json`` pointer and ``manifest.json`` are installed last. A
failed daily check writes nothing. A version that is already live is refused
so the current pointer cannot name a torn directory.
"""

from __future__ import annotations

import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from gamelog.paths import ensure_outside_repository
from gamelog.publish import dumps, ensure_new_version, read_local_manifest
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


def default_version(now: datetime) -> str:
    """Return a version stamp that changes on every clock reading."""
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    return now.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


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

    def publish(self, version: str, publication: Publication) -> None:
        """Validate, write versioned files, then swap latest and the manifest."""
        _validate(publication)
        root = ensure_outside_repository(self.output_dir)
        current = read_local_manifest(root / "manifest.json")
        live = None if current is None else current.get("version")
        ensure_new_version(live if isinstance(live, str) else None, version)
        version_root = root / "v" / version
        _write_tree(version_root, publication, version)
        public_root = root / "data" / "v1"
        _write_public_without_latest(public_root, publication, version)
        _write_current_games(public_root / "public", publication)
        if publication.gate is not None:
            _atomic_write(public_root / "public" / "gate.json", dumps(publication.gate))
        _atomic_write(public_root / "public" / "latest" / "slate.json", dumps(publication.latest))
        _atomic_write(root / "manifest.json", dumps(_manifest(version, publication)))


def publish_predictions(
    conn: Any,
    output_dir: Path,
    *,
    now: datetime,
    version: str | None = None,
) -> Publication:
    """Check, build, and publish. A failed check leaves latest untouched."""
    run_daily_check(conn, now)
    publication = build_publication(conn, now=now)
    stamp = version or default_version(now)
    LocalDirectoryTarget(output_dir).publish(stamp, publication)
    return publication


def _validate(publication: Publication) -> None:
    for slate in publication.slates.values():
        validate_slate(slate)
    validate_slate(publication.latest)
    for document in publication.games.values():
        validate_game_point(document)
    if publication.gate is not None:
        validate_gate(publication.gate)


def _write_tree(root: Path, publication: Publication, version: str) -> None:
    public = root / "public"
    for date_et, slate in publication.slates.items():
        _atomic_write(public / "slates" / f"{date_et}.json", dumps(slate))
    for (game_id, point), document in publication.games.items():
        text = dumps(document)
        _atomic_write(public / "games" / game_id / point / f"{version}.json", text)
        _write_immutable(public / "games" / game_id / f"{point}.json", text)
    _write_current_games(public, publication)
    _atomic_write(public / "latest" / "slate.json", dumps(publication.latest))
    (root / "pro").mkdir(parents=True, exist_ok=True)


def _write_public_without_latest(public_root: Path, publication: Publication, version: str) -> None:
    public = public_root / "public"
    for date_et, slate in publication.slates.items():
        _atomic_write(public / "slates" / f"{date_et}.json", dumps(slate))
    for (game_id, point), document in publication.games.items():
        text = dumps(document)
        _atomic_write(public / "games" / game_id / point / f"{version}.json", text)
        _write_immutable(public / "games" / game_id / f"{point}.json", text)
    (public_root / "pro").mkdir(parents=True, exist_ok=True)
    (public / "latest").mkdir(parents=True, exist_ok=True)


def _write_current_games(public: Path, publication: Publication) -> None:
    """Write the 60-second current game files. These URLs may change."""
    for (game_id, point), document in publication.games.items():
        _atomic_write(public / "latest" / "games" / game_id / f"{point}.json", dumps(document))


def _write_immutable(path: Path, text: str) -> None:
    """Write ``path`` only when it does not already exist.

    CloudFront caches ``/data/v1/public/games/*`` as immutable. A later line
    fill must not change bytes already published at that URL.
    """
    if path.is_file():
        return
    _atomic_write(path, text)


def _manifest(version: str, publication: Publication) -> dict[str, Any]:
    return {
        "version": version,
        "date_et": publication.date_et,
        "latest": "data/v1/public/latest/slate.json",
        "slates": {
            date_et: f"data/v1/public/slates/{date_et}.json" for date_et in publication.slates
        },
        "games": {
            f"{game_id}/{point}": f"data/v1/public/latest/games/{game_id}/{point}.json"
            for game_id, point in publication.games
        },
        "immutable_games": {
            f"{game_id}/{point}": f"data/v1/public/games/{game_id}/{point}/{version}.json"
            for game_id, point in publication.games
        },
    }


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
