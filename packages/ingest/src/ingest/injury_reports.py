"""Fetch one official NBA injury-report PDF and archive it.

The league publishes files at ``https://ak-static.cms.nba.com/referee/injury/``.
Through ``2025-12-22 08:59`` Eastern the name is
``Injury-Report_YYYY-MM-DD_HHAM.pdf`` or ``HHPM.pdf``, and slots are hourly.
Starting ``2025-12-22 09:00`` Eastern the name is
``Injury-Report_YYYY-MM-DD_HH_MMAM.pdf`` or ``HH_MMPM.pdf``, and slots are
every 15 minutes. ``HH`` is the Eastern hour on a 12-hour clock, from 01 to
12. ``MM`` is the minute.

Before that change a report was made 30 minutes after the time in its name, or 45
in the last three days. ``latest_public`` accounts for it.

Given a timestamp ``T``, this module requests only the newest slot that was
public at ``T``. A 403 or 404 means that slot was not published. The walk then steps
backward in UTC, up to 24 hours, and formats each instant in
``America/New_York``. Stepping in UTC keeps the spring-forward gap from
raising and keeps the repeated fall-back hour from requesting the same URL
twice. A lookback that crosses ``2025-12-22 09:00`` Eastern uses 15-minute
slots on the new side and hourly slots on the old side. The first published
file is stored. Later slots are not requested.

Raw bytes go to the raw bucket at
``nba/injury-reports/YYYY/MM/DD/<filename>``, using the Eastern calendar
date. ``injury_reports`` stores ``url``, ``published_at_et``, ``sha256``,
``s3_key``, and ``parse_status``. ``parse_status`` is ``ok`` once those
bytes are archived. This module does not read player rows out of the PDF.
"""

from __future__ import annotations

import hashlib
import math
import os
import tempfile
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from ingest.schedule import path_inside_repository

ET = ZoneInfo("America/New_York")
BASE_URL = "https://ak-static.cms.nba.com/referee/injury/"
FILENAME_TRANSITION = datetime(2025, 12, 22, 9, 0, tzinfo=ET)
SLOT_MINUTES = 15
SLOT = timedelta(minutes=SLOT_MINUTES)
LEGACY_SLOT = timedelta(hours=1)
# A file name since the first time of a pair is public that long after its time, newest pair first.
# Before FILENAME_TRANSITION a file was made 30 minutes after the time in its name, and 45 minutes
# after it in the last three days. It was on the site less than a minute after it was made.
PUBLIC_DELAYS = (
    (FILENAME_TRANSITION.astimezone(UTC), timedelta(0)),
    (datetime(2025, 12, 19, 16, 0, tzinfo=ET).astimezone(UTC), timedelta(minutes=46)),
    (datetime.min.replace(tzinfo=UTC), timedelta(minutes=31)),
)
LOOKBACK = timedelta(hours=24)
MIN_REQUEST_INTERVAL = 1.0
ARCHIVED_PARSE_STATUS = "ok"
_MISSING_STATUSES = frozenset({403, 404})


class InjuryReportError(Exception):
    """The injury report could not be fetched."""


class InjuryReportHttpError(InjuryReportError):
    """An HTTP status other than a published file or a not-yet-published slot."""

    def __init__(self, status: int, url: str) -> None:
        self.status = status
        self.url = url
        super().__init__(f"HTTP {status}")


@dataclass(frozen=True)
class FetchedInjuryReport:
    """One fetch attempt.

    ``status`` is ``ok`` when a PDF was archived, or ``missing`` when every
    slot in the 24-hour window was unpublished. The other fields are set
    only for ``ok``.
    """

    status: str
    url: str | None
    published_at_et: datetime | None
    sha256: str | None
    s3_key: str | None
    parse_status: str | None
    report_id: int | None


def _as_utc(instant: datetime) -> datetime:
    """Return ``instant`` as UTC. A naive value is rejected."""
    if instant.tzinfo is None or instant.utcoffset() is None:
        raise ValueError("timestamp must be timezone-aware")
    return instant.astimezone(UTC)


def _as_et(instant: datetime) -> datetime:
    """Return the real Eastern wall time of ``instant``.

    Converting through UTC first turns a spring-forward gap, such as
    02:30 on the transition morning, into the instant that actually exists.
    """
    return _as_utc(instant).astimezone(ET)


def _uses_current_filename(et: datetime) -> bool:
    """True when ``et`` is at or after the underscored-minute filename cutoff."""
    return et >= FILENAME_TRANSITION


def latest_public(target: datetime) -> datetime:
    """Return the latest ``published_at_et`` whose report was public at ``target``.

    ``published_at_et`` is the time in the file name. ``PUBLIC_DELAYS`` says how long
    after it a report was public.
    """
    latest = _as_utc(target)
    for since, delay in PUBLIC_DELAYS:
        if _as_utc(target) - delay >= since:
            return min(latest, _as_utc(target) - delay)
        latest = since - timedelta(microseconds=1)
    raise ValueError("target is out of range")


def public_from(slot: datetime) -> datetime:
    """Return the first time at which the report named after ``slot`` was public."""
    utc = _as_utc(slot)
    return utc + next(delay for since, delay in PUBLIC_DELAYS if utc >= since)


def _clock_label(et: datetime) -> str:
    """Format an Eastern time as the filename clock for that calendar date.

    Before ``FILENAME_TRANSITION`` the label is ``HHAM`` or ``HHPM``. From
    that instant on it is ``HH_MMAM`` or ``HH_MMPM``. Hour 0 and hour 12 are
    both written as 12. ``%p`` is not used, because that token follows the
    process locale.
    """
    hour = et.hour
    if hour == 0:
        hour12, suffix = 12, "AM"
    elif hour < 12:
        hour12, suffix = hour, "AM"
    elif hour == 12:
        hour12, suffix = 12, "PM"
    else:
        hour12, suffix = hour - 12, "PM"
    if _uses_current_filename(et):
        return f"{hour12:02d}_{et.minute:02d}{suffix}"
    return f"{hour12:02d}{suffix}"


def injury_report_filename(instant: datetime) -> str:
    """Return the official NBA filename for ``instant`` in Eastern time."""
    et = _as_et(instant)
    return f"Injury-Report_{et:%Y-%m-%d}_{_clock_label(et)}.pdf"


def injury_report_url(instant: datetime) -> str:
    """Return the official NBA URL for the Eastern clock time of ``instant``."""
    return BASE_URL + injury_report_filename(instant)


def injury_report_s3_key(instant: datetime) -> str:
    """Return the raw-bucket key. The date folders are the Eastern calendar date."""
    et = _as_et(instant)
    return f"nba/injury-reports/{et:%Y}/{et:%m}/{et:%d}/{injury_report_filename(instant)}"


def _floor_slot(utc: datetime) -> datetime:
    """Drop seconds and move back to the published slot at or before ``utc``.

    Instants before ``FILENAME_TRANSITION`` floor to the hour. Later instants
    floor to 15 minutes. Eastern offsets are whole hours, so flooring the UTC
    minute matches the Eastern clock.
    """
    trimmed = utc.replace(second=0, microsecond=0)
    if _uses_current_filename(trimmed.astimezone(ET)):
        minute = (trimmed.minute // SLOT_MINUTES) * SLOT_MINUTES
        return trimmed.replace(minute=minute)
    return trimmed.replace(minute=0)


def _previous_slot(cursor: datetime) -> datetime:
    """Return the next older published slot.

    A 15-minute step that lands before ``FILENAME_TRANSITION`` is floored to
    that hour, so the walk does not request unpublished quarter hours from
    the legacy era.
    """
    if _uses_current_filename(cursor.astimezone(ET)):
        previous = cursor - SLOT
        if not _uses_current_filename(previous.astimezone(ET)):
            return previous.replace(minute=0, second=0, microsecond=0)
        return previous
    return cursor - LEGACY_SLOT


def candidate_slots(target: datetime) -> list[datetime]:
    """Return UTC instants of reports public at ``target``, newest first, over 24 hours.

    The first instant is ``latest_public(target)`` floored to the slot width
    for that Eastern date. Each later instant is the previous published slot. A URL
    that was already produced (the repeated Eastern hour after a fall-back)
    is left out, so the same file is not requested twice. Nothing older than
    24 hours is included.
    """
    start = _floor_slot(latest_public(target))
    earliest = start - LOOKBACK
    slots: list[datetime] = []
    seen: set[str] = set()
    cursor = start
    while cursor >= earliest:
        url = injury_report_url(cursor)
        if url not in seen:
            seen.add(url)
            slots.append(cursor)
        cursor = _previous_slot(cursor)
    return slots


class InjuryReportClient:
    """HTTP client for one injury-report PDF.

    Consecutive requests are at least ``min_interval`` seconds apart.
    ``min_interval`` must be finite and at least 1 second. ``clock`` and
    ``sleep`` are injectable so a test can prove the gap without waiting on
    the wall clock. A 403 or 404 is returned as ``None`` and is not retried.
    A 200 whose bytes do not start with ``%PDF-`` is an error.
    """

    def __init__(
        self,
        *,
        transport: httpx.BaseTransport | None = None,
        min_interval: float = MIN_REQUEST_INTERVAL,
        timeout: float = 30.0,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if not math.isfinite(min_interval) or min_interval < MIN_REQUEST_INTERVAL:
            raise ValueError(f"min_interval must be finite and >= {MIN_REQUEST_INTERVAL}")
        self._http = httpx.Client(
            transport=transport,
            timeout=timeout,
            headers={"user-agent": "sports-lab/injury-report", "accept": "application/pdf"},
        )
        self._min_interval = min_interval
        self._sleep = sleep
        self._clock = clock
        self._last: float | None = None

    def close(self) -> None:
        """Close the underlying HTTP client."""
        self._http.close()

    def _throttle(self) -> None:
        """Sleep until this call is at least ``min_interval`` after the previous one."""
        if self._last is None:
            return
        wait = self._min_interval - (self._clock() - self._last)
        if wait > 0:
            self._sleep(wait)

    def get(self, url: str) -> bytes | None:
        """GET ``url`` once.

        ``None`` means the file is not published (HTTP 403 or 404). Any other
        non-200 status, an empty body, a body that does not start with
        ``%PDF-``, or a transport failure is raised.
        """
        self._throttle()
        self._last = self._clock()
        try:
            response = self._http.get(url)
        except httpx.TransportError as exc:
            raise InjuryReportError("network error") from exc
        if response.status_code in _MISSING_STATUSES:
            return None
        if response.status_code != 200:
            raise InjuryReportHttpError(response.status_code, url)
        body = response.content
        if not body:
            raise InjuryReportError("injury report body was empty")
        if not body.startswith(b"%PDF-"):
            raise InjuryReportError("injury report body is not a PDF")
        return body


def _reject_checkout_output(local_dir: Path | None) -> None:
    """Raise when a local copy would land inside a git work tree."""
    if local_dir is None:
        return
    if path_inside_repository(Path(local_dir)):
        raise ValueError("injury report path is inside the git repository")


def _write_local(directory: Path, filename: str, body: bytes) -> None:
    """Write ``body`` outside the checkout. The previous file is replaced in place."""
    _reject_checkout_output(directory)
    destination_dir = Path(os.path.abspath(Path(os.path.expanduser(directory))))
    destination = destination_dir / filename
    if path_inside_repository(destination):
        raise ValueError("injury report path is inside the git repository")
    destination_dir.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".injury-", suffix=".tmp", dir=destination_dir)
    temp_path = Path(temporary)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(body)
        os.replace(temp_path, destination)
    except Exception:
        temp_path.unlink(missing_ok=True)
        raise


def _report_id(row: Mapping[str, Any] | tuple[Any, ...]) -> int:
    if isinstance(row, Mapping):
        return int(row["report_id"])
    return int(row[0])


def _upsert(
    conn: Any,
    *,
    url: str,
    published_at_et: datetime,
    sha256: str,
    s3_key: str,
    parse_status: str,
) -> int:
    """Insert the report, or update the row that already uses this URL."""
    row = conn.execute(
        """
        INSERT INTO injury_reports (url, published_at_et, sha256, s3_key, parse_status)
        VALUES (%(url)s, %(published_at_et)s, %(sha256)s, %(s3_key)s, %(parse_status)s)
        ON CONFLICT (url) DO UPDATE
        SET published_at_et = EXCLUDED.published_at_et,
            sha256 = EXCLUDED.sha256,
            s3_key = EXCLUDED.s3_key,
            parse_status = EXCLUDED.parse_status
        RETURNING report_id
        """,
        {
            "url": url,
            "published_at_et": published_at_et,
            "sha256": sha256,
            "s3_key": s3_key,
            "parse_status": parse_status,
        },
    ).fetchone()
    if row is None:
        raise RuntimeError("injury_reports upsert did not return a row")
    return _report_id(row)


def fetch_injury_report(
    target: datetime,
    *,
    client: InjuryReportClient,
    s3_client: Any,
    bucket: str,
    conn: Any,
    local_dir: Path | None = None,
) -> FetchedInjuryReport:
    """Archive the injury PDF for ``target`` and upsert ``injury_reports``.

    ``local_dir``, when set, receives a copy of the same bytes. It must sit
    outside the git checkout. An existing file there is not read back; the
    bytes always come from HTTP. ``conn`` must return dict rows. The caller
    commits.
    """
    _reject_checkout_output(local_dir)
    for slot in candidate_slots(target):
        url = injury_report_url(slot)
        body = client.get(url)
        if body is None:
            continue
        digest = hashlib.sha256(body).hexdigest()
        key = injury_report_s3_key(slot)
        s3_client.put_object(
            Bucket=bucket,
            Key=key,
            Body=body,
            ContentType="application/pdf",
        )
        if local_dir is not None:
            _write_local(Path(local_dir), injury_report_filename(slot), body)
        report_id = _upsert(
            conn,
            url=url,
            published_at_et=slot,
            sha256=digest,
            s3_key=key,
            parse_status=ARCHIVED_PARSE_STATUS,
        )
        return FetchedInjuryReport(
            status="ok",
            url=url,
            published_at_et=slot,
            sha256=digest,
            s3_key=key,
            parse_status=ARCHIVED_PARSE_STATUS,
            report_id=report_id,
        )
    return FetchedInjuryReport(
        status="missing",
        url=None,
        published_at_et=None,
        sha256=None,
        s3_key=None,
        parse_status=None,
        report_id=None,
    )
