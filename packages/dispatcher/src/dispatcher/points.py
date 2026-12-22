"""Snapshot lead times and the half-open window before tip.

``SNAPSHOT_POINTS`` is ordered from the earliest opening to the one closest
to tip. A point ``p`` is due when ``tip - p <= now < tip``.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

SNAPSHOT_POINTS: tuple[str, ...] = ("12h", "6h", "3h", "1h")
POINT_HOURS: dict[str, int] = {"12h": 12, "6h": 6, "3h": 3, "1h": 1}


def point_offset(point: str) -> timedelta:
    """Return how long before tip the named point opens."""
    try:
        hours = POINT_HOURS[point]
    except KeyError:
        raise ValueError(f"unknown snapshot point {point}") from None
    return timedelta(hours=hours)


def point_is_due(point: str, tip: datetime, now: datetime) -> bool:
    """True when ``now`` is inside the half-open window for ``point``."""
    _require_aware(tip, "tip")
    _require_aware(now, "now")
    if now >= tip:
        return False
    return now >= tip - point_offset(point)


def target_at(point: str, tip: datetime) -> datetime:
    """Return the instant the point opens, which ``snapshot_runs.target_at`` stores."""
    _require_aware(tip, "tip")
    return tip - point_offset(point)


def format_utc(value: datetime) -> str:
    """Render an aware timestamp as UTC ISO-8601 with a numeric offset."""
    _require_aware(value, "timestamp")
    return value.astimezone(UTC).isoformat()


def parse_utc(value: str) -> datetime:
    """Parse an ISO-8601 timestamp and return it in UTC."""
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    parsed = datetime.fromisoformat(text)
    _require_aware(parsed, "timestamp")
    return parsed.astimezone(UTC)


def _require_aware(value: datetime, label: str) -> None:
    if value.tzinfo is None:
        raise ValueError(f"{label} must be timezone-aware")
