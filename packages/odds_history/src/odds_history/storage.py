"""On-disk layout, atomic writes, and validity checks. Files live outside git."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1


def snapshot_path(out: Path, sport: str, season: str, event_id: str, label: str) -> Path:
    return Path(out) / sport / season / event_id / f"{label}.json"


def events_cache_path(out: Path, sport: str, season: str, day: str, step_days: int) -> Path:
    return Path(out) / sport / season / "_events" / f"{day}_{step_days}d.json"


def write_json_atomic(path: Path, obj: Any) -> None:
    """Write to a temp file in the same directory, then rename over the target."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, separators=(",", ":"))
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def _load(path: Path) -> dict | None:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def read_valid_snapshot(path: Path, event_id: str) -> dict | None:
    data = _load(path)
    if data is None or data.get("schema_version") != SCHEMA_VERSION:
        return None
    if data.get("event_id") != event_id:
        return None
    body = data.get("body")
    if not isinstance(body, dict) or "timestamp" not in body or "data" not in body:
        return None
    if not data.get("visible_time"):
        return None
    return data


def read_valid_events(path: Path) -> dict | None:
    data = _load(path)
    if data is None or data.get("schema_version") != SCHEMA_VERSION:
        return None
    body = data.get("body")
    if not isinstance(body, dict) or not isinstance(body.get("data"), list):
        return None
    return data
