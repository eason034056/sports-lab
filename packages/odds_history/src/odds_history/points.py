"""The moments before a game at which prices are asked for."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from .config import NEWS_MINUTES, NEWS_REPORTS, OFFSET_HOURS, point_label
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
    """The last ``NEWS_REPORTS`` pairs of prices, before and after an hourly report.

    When tip is between the two minutes, the first of them is added alone. It shows how the
    price went on after the last report.
    """
    tip = event.commence_time.astimezone(UTC)
    before, after = (timedelta(minutes=m) for m in NEWS_MINUTES)
    hour = tip.replace(minute=0, second=0, microsecond=0)
    times = [hour + before] if hour + before < tip else []
    if hour + after >= tip:
        hour -= timedelta(hours=1)
    for back in range(NEWS_REPORTS):
        start = hour - timedelta(hours=back)
        times += [start + before, start + after]
    return tuple(Point(f"N-{at:%Y%m%dT%H%MZ}", at, suffix=".json.gz") for at in sorted(set(times)))
