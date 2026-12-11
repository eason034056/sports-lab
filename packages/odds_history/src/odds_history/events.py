"""Find the events of a season through the cheap historical events endpoint."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path

from . import storage
from .client import OddsClient
from .config import EVENTS_CALL_COST, PROPS_START, SPORT
from .credits import CreditGuard


@dataclass(frozen=True)
class Event:
    id: str
    commence_time: datetime


def iso(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_time(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def window_starts(start: date, end: date, step_days: int) -> list[datetime]:
    """Query moments (12:00Z of each step) covering start..end. Clamped to props history."""
    start = max(start, PROPS_START.date())
    out = []
    day = start
    while day <= end:
        out.append(datetime.combine(day, time(12, 0), tzinfo=UTC))
        day += timedelta(days=step_days)
    return out


def window_end(query: datetime, step_days: int) -> datetime:
    """Last moment covered by the window that starts at `query`."""
    return query + timedelta(days=step_days) - timedelta(seconds=1)


def _events_from(body: dict, lo: datetime, hi: datetime) -> list[Event]:
    """Events of one window. Anything tipping off outside it is dropped, whatever the API sent."""
    events = (
        Event(e["id"], parse_time(e["commence_time"]))
        for e in body.get("data", [])
        if e.get("sport_key", SPORT) == SPORT
    )
    return [e for e in events if lo <= e.commence_time <= hi]


def _select(
    found: dict[str, Event], limit: int | None, event_ids: Iterable[str] | None
) -> list[Event]:
    events = sorted(found.values(), key=lambda e: (e.commence_time, e.id))
    if event_ids:
        wanted = set(event_ids)
        events = [e for e in events if e.id in wanted]
    return events[:limit] if limit else events


def load_cached_events(
    out: Path, season: str, start: date, end: date, step_days: int
) -> tuple[list[Event], int, int]:
    """Events from cache only. Returns (events, cached windows, total windows)."""
    found: dict[str, Event] = {}
    cached = 0
    starts = window_starts(start, end, step_days)
    for query in starts:
        path = storage.events_cache_path(out, SPORT, season, query.date().isoformat(), step_days)
        data = storage.read_valid_events(path)
        if data is None:
            continue
        cached += 1
        for ev in _events_from(data["body"], query, window_end(query, step_days)):
            found[ev.id] = ev
    return _select(found, None, None), cached, len(starts)


def discover_events(
    client: OddsClient,
    guard: CreditGuard,
    out: Path,
    season: str,
    start: date,
    end: date,
    step_days: int,
    now: Callable[[], datetime],
    limit: int | None = None,
    event_ids: Iterable[str] | None = None,
    on_call: Callable[[], None] | None = None,
) -> list[Event]:
    found: dict[str, Event] = {}
    wanted = set(event_ids or ())
    for query in window_starts(start, end, step_days):
        if query > now():
            break
        end_of_window = window_end(query, step_days)
        path = storage.events_cache_path(out, SPORT, season, query.date().isoformat(), step_days)
        data = storage.read_valid_events(path)
        if data is None:
            guard.check(EVENTS_CALL_COST)
            requested_at = now()
            resp = client.get(
                f"/v4/historical/sports/{SPORT}/events",
                {
                    "date": iso(query),
                    "commenceTimeFrom": iso(query),
                    "commenceTimeTo": iso(end_of_window),
                    "dateFormat": "iso",
                },
            )
            guard.record(resp.headers, EVENTS_CALL_COST)
            if on_call:
                on_call()
            data = {
                "schema_version": storage.SCHEMA_VERSION,
                "kind": "events",
                "requested_date": iso(query),
                "requested_at": iso(requested_at),
                "step_days": step_days,
                "headers": {
                    k: resp.headers[k]
                    for k in ("x-requests-used", "x-requests-remaining", "x-requests-last")
                    if k in resp.headers
                },
                "body": resp.json,
            }
            # A window that reaches into the present may still gain games: do not cache it.
            if end_of_window < now():
                storage.write_json_atomic(path, data)
        for ev in _events_from(data["body"], query, end_of_window):
            found[ev.id] = ev
        if limit and len(found) >= limit:
            break
        if wanted and wanted <= found.keys():
            break
    return _select(found, limit, wanted)
