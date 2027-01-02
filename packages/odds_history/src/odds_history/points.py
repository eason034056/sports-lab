"""The moments before a game at which prices are asked for."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from .config import NEWS_HOURS, NEWS_MINUTES, OFFSET_HOURS, point_label
from .events import Event


@dataclass(frozen=True)
class Point:
    label: str
    at: datetime
    offset_hours: int | None = None
    # News files are many, so they are compressed. The importer reads only ``.json``.
    suffix: str = ".json"


Points = Callable[[Event], tuple[Point, ...]]


def offset_points(event: Event, offsets: tuple[int, ...] = OFFSET_HOURS) -> tuple[Point, ...]:
    """Fixed hours before tip."""
    return tuple(
        Point(point_label(h), event.commence_time - timedelta(hours=h), h) for h in offsets
    )


def news_points(event: Event) -> tuple[Point, ...]:
    """The same minutes of each hour, from ``NEWS_HOURS`` before tip up to tip."""
    tip = event.commence_time.astimezone(UTC)
    start = tip - timedelta(hours=NEWS_HOURS)
    hour = start.replace(minute=0, second=0, microsecond=0)
    found = []
    while hour < tip:
        for minute in NEWS_MINUTES:
            at = hour + timedelta(minutes=minute)
            if start <= at < tip:
                found.append(Point(f"N-{at:%Y%m%dT%H%MZ}", at, suffix=".json.gz"))
        hour += timedelta(hours=1)
    return tuple(found)
