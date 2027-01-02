"""Download historical event-odds snapshots for a list of events."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import storage
from .client import ApiError, OddsClient, RetryExhausted
from .config import (
    DATE_FORMAT,
    MARKETS,
    ODDS_FORMAT,
    PROPS_START,
    REGIONS,
    SPORT,
    call_cost,
)
from .credits import CreditGuard
from .events import Event, iso
from .points import Points, offset_points

# A long download prints one line for this many saved files.
PROGRESS_EVERY = 200
HEADER_KEYS = ("x-requests-used", "x-requests-remaining", "x-requests-last")


@dataclass
class SeasonStats:
    games: int = 0
    fetched: int = 0
    skipped: int = 0
    before_props_start: int = 0
    in_future: int = 0
    failed: int = 0
    failures: list[str] = field(default_factory=list)


def pending_snapshots(
    out: Path,
    season: str,
    events: list[Event],
    now: datetime,
    points: Points = offset_points,
) -> int:
    """How many snapshots a run would still fetch (not saved, not clamped, not future)."""
    n = 0
    for ev in events:
        for point in points(ev):
            if point.at < PROPS_START or point.at > now:
                continue
            path = storage.snapshot_path(out, SPORT, season, ev.id, point.label, point.suffix)
            if not storage.is_safe_event_id(ev.id):
                continue
            if storage.read_valid_snapshot(path, ev.id) is None:
                n += 1
    return n


def download_events(
    client: OddsClient,
    guard: CreditGuard,
    out: Path,
    season: str,
    events: list[Event],
    now: Callable[[], datetime],
    points: Points = offset_points,
    markets: tuple[str, ...] = MARKETS,
    regions: tuple[str, ...] = REGIONS,
    log: Callable[[str], None] = lambda _m: None,
) -> SeasonStats:
    stats = SeasonStats(games=len(events))
    estimate = call_cost(markets, regions)
    for number, ev in enumerate(events, 1):
        if not storage.is_safe_event_id(ev.id):
            stats.failed += 1
            stats.failures.append(f"{ev.id}: unsafe event id")
            log(f"skipped unsafe event id {ev.id}")
            continue
        for point in points(ev):
            label, at = point.label, point.at
            path = storage.snapshot_path(out, SPORT, season, ev.id, label, point.suffix)
            if storage.read_valid_snapshot(path, ev.id) is not None:
                stats.skipped += 1
                continue
            if at < PROPS_START:
                stats.before_props_start += 1
                continue
            if at > now():
                stats.in_future += 1
                continue
            guard.check(estimate)  # raises CreditGuardStop before the paid call
            requested_at = now()
            try:
                resp = client.get(
                    f"/v4/historical/sports/{SPORT}/events/{ev.id}/odds",
                    {
                        "date": iso(at),
                        "regions": ",".join(regions),
                        "markets": ",".join(markets),
                        "oddsFormat": ODDS_FORMAT,
                        "dateFormat": DATE_FORMAT,
                    },
                    cost=estimate,
                )
            except ApiError as exc:
                if exc.status in (401, 403):
                    raise
                stats.failed += 1
                stats.failures.append(f"{ev.id} {label}: {exc}")
                log(f"failed {ev.id} {label}: {exc}")
                continue
            except RetryExhausted as exc:
                log(f"gave up on {ev.id} {label}: {exc}")
                raise
            guard.record(resp.headers, estimate)
            body = resp.json
            data = body.get("data") or {}
            bookmakers = data.get("bookmakers") or []
            returned = sorted({m["key"] for b in bookmakers for m in b.get("markets", [])})
            storage.write_json_atomic(
                path,
                {
                    "schema_version": storage.SCHEMA_VERSION,
                    "sport": SPORT,
                    "season": season,
                    "event_id": ev.id,
                    "point": label,
                    "offset_hours": point.offset_hours,
                    "commence_time": iso(ev.commence_time),
                    "requested_date": iso(at),
                    "requested_at": iso(requested_at),
                    "visible_time": body.get("timestamp"),
                    "previous_timestamp": body.get("previous_timestamp"),
                    "next_timestamp": body.get("next_timestamp"),
                    "headers": {k: resp.headers[k] for k in HEADER_KEYS if k in resp.headers},
                    "regions": list(regions),
                    "markets_requested": list(markets),
                    "markets_returned": returned,
                    "bookmaker_count": len(bookmakers),
                    "body": body,
                },
            )
            stats.fetched += 1
            if stats.fetched % PROGRESS_EVERY == 0:
                log(f"{season}: saved {stats.fetched} files, game {number} of {len(events)}")
    return stats
