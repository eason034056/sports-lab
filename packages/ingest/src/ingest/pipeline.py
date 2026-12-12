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


def run_schedule(conn: Any, client: Any, *, now: datetime, publisher: Any) -> dict[str, Any]:
    """Ingest today and tomorrow, check, then publish."""
    today, tomorrow = schedule_window(now)
    games, problems = ingest_schedule(conn, client, [today, tomorrow], available_at=now)
    payload = schedule_payload(games, now)
    report = run_checks(conn, payload, problems)
    publish_schedule(publisher, payload, report)
    return payload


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
    publisher: Any,
    *,
    now: datetime,
    lookback_days: int = 3,
) -> DailyResult:
    """Ingest the schedule and recent box scores, then publish when checks pass.

    Rejected stat rows and schedule problems fail the check. ``publisher``
    is not called in that case.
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
    publish_schedule(publisher, payload, report)
    return DailyResult(payload=payload, diff=diff, report=report)
