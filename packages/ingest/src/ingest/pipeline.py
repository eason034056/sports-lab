"""Run a schedule ingest, a box-score ingest, and the pre-publish checks."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from ingest.box_scores import BoxScoreDiff, ingest_box_scores
from ingest.checks import CheckReport, publish_schedule, run_checks
from ingest.schedule import (
    ingest_schedule,
    recent_game_dates,
    schedule_payload,
    schedule_window,
)


@dataclass(frozen=True)
class DailyResult:
    """The payload, diff, and check report from one daily run."""

    payload: dict[str, Any]
    diff: BoxScoreDiff
    report: CheckReport


def run_schedule(
    conn: Any,
    client: Any,
    *,
    now: datetime,
    publisher: Any | None = None,
) -> tuple[dict[str, Any], CheckReport]:
    """Ingest today and tomorrow, then check.

    ``publisher`` receives the payload only when checks pass. Pass ``None``
    when the caller must commit before the file is replaced.
    """
    today, tomorrow = schedule_window(now)
    games, problems = ingest_schedule(conn, client, [today, tomorrow], available_at=now)
    payload = schedule_payload(games, now)
    report = run_checks(conn, payload, problems)
    if publisher is not None:
        publish_schedule(publisher, payload, report)
    return payload, report


def run_box_scores(
    conn: Any,
    client: Any,
    *,
    now: datetime,
    lookback_days: int = 3,
) -> BoxScoreDiff:
    """Ingest box scores for the last ``lookback_days`` Eastern dates."""
    today, _tomorrow = schedule_window(now)
    return ingest_box_scores(
        conn,
        client,
        recent_game_dates(today, lookback_days),
        available_at=now,
    )


def run_daily(
    conn: Any,
    client: Any,
    publisher: Any | None = None,
    *,
    now: datetime,
    lookback_days: int = 3,
) -> DailyResult:
    """Ingest today and tomorrow, then box scores for the lookback window.

    The schedule window stays ``[today, tomorrow]``. Box scores cover the
    last ``lookback_days`` Eastern dates. A box for a game that is not in
    ``games`` is skipped inside the box-score ingest, so it does not fail
    this check. Rejected stat rows and schedule problems fail the check.
    ``publisher`` is called only when the check passes. Pass ``None`` when
    the caller must commit before the file is replaced.
    """
    today, tomorrow = schedule_window(now)
    games, problems = ingest_schedule(conn, client, [today, tomorrow], available_at=now)
    diff = ingest_box_scores(
        conn,
        client,
        recent_game_dates(today, lookback_days),
        available_at=now,
    )
    if diff.rejected:
        problems = [*problems, f"{diff.rejected} box score rows were rejected"]
    payload = schedule_payload(games, now)
    report = run_checks(conn, payload, problems)
    if publisher is not None:
        publish_schedule(publisher, payload, report)
    return DailyResult(payload=payload, diff=diff, report=report)
