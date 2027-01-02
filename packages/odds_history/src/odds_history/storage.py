"""On-disk layout, atomic writes, and validity checks. Files live outside git."""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import re
import tempfile
import zlib
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
_SAFE_EVENT_ID = re.compile(r"^[A-Za-z0-9_-]+$")


def is_safe_event_id(event_id: str) -> bool:
    """True when `event_id` is a single path segment and cannot retarget a URL."""
    return isinstance(event_id, str) and _SAFE_EVENT_ID.fullmatch(event_id) is not None


def event_id_dirname(event_id: str) -> str:
    """Directory name that stays inside the season folder for any event id."""
    if is_safe_event_id(event_id):
        return event_id
    digest = hashlib.sha256(str(event_id).encode("utf-8", "replace")).hexdigest()[:16]
    return f"rejected-{digest}"


def snapshot_path(
    out: Path, sport: str, season: str, event_id: str, label: str, suffix: str = ".json"
) -> Path:
    return Path(out) / sport / season / event_id_dirname(event_id) / f"{label}{suffix}"


def events_cache_path(out: Path, sport: str, season: str, day: str, step_days: int) -> Path:
    return Path(out) / sport / season / "_events" / f"{day}_{step_days}d.json"


def write_json_atomic(path: Path, obj: Any) -> None:
    """Write to a temp file in the same directory, then rename over the target.

    A path that ends in ``.gz`` is compressed.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        raw = json.dumps(obj, separators=(",", ":")).encode("utf-8")
        with os.fdopen(fd, "wb") as fh:
            fh.write(gzip.compress(raw) if path.suffix == ".gz" else raw)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def _load(path: Path) -> dict | None:
    try:
        raw = Path(path).read_bytes()
        if Path(path).suffix == ".gz":
            raw = gzip.decompress(raw)
        data = json.loads(raw.decode("utf-8"))
    except (OSError, EOFError, ValueError, zlib.error):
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
