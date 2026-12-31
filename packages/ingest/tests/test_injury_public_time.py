"""An old injury report is used only from the time when it was really public.

Before 2025-12-22 09:00 ET a file is named 30 minutes before it was made. The file
``05PM`` was made at 05:30 PM and was on the site less than a minute later. From the
file ``04PM`` of 2025-12-19 on, it is 45 minutes.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from ingest.injury_parse import select_injury_report_as_of
from ingest.injury_reports import (
    ET,
    candidate_slots,
    injury_report_filename,
    latest_public,
    public_from,
)


def et(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=ET)


def store(conn: object, *times: datetime) -> None:
    for time in times:
        name = injury_report_filename(time)
        conn.execute(  # type: ignore[attr-defined]
            """
            INSERT INTO injury_reports (url, published_at_et, sha256, s3_key, parse_status)
            VALUES (%(name)s, %(time)s, 'sha', %(name)s, 'ok')
            """,
            {"name": name, "time": time},
        )


EXPECTED = [
    # Old names: the report of the hour is public 31 minutes after the hour.
    ("2025-01-15T17:00", "2025-01-15_04PM"),
    ("2025-01-15T17:10", "2025-01-15_04PM"),
    ("2025-01-15T17:30", "2025-01-15_04PM"),
    ("2025-01-15T17:31", "2025-01-15_05PM"),
    ("2025-01-15T17:59", "2025-01-15_05PM"),
    ("2025-01-15T00:10", "2025-01-14_11PM"),
    # Names of the last days are 45 minutes early. The report of 03 PM is the last with 30.
    ("2025-12-19T15:31", "2025-12-19_03PM"),
    ("2025-12-19T16:31", "2025-12-19_03PM"),
    ("2025-12-19T16:45", "2025-12-19_03PM"),
    ("2025-12-19T16:46", "2025-12-19_04PM"),
    ("2025-12-21T17:31", "2025-12-21_04PM"),
    ("2025-12-21T17:45", "2025-12-21_04PM"),
    ("2025-12-21T17:46", "2025-12-21_05PM"),
    # The morning when the names changed.
    ("2025-12-22T08:45", "2025-12-22_07AM"),
    ("2025-12-22T08:46", "2025-12-22_08AM"),
    ("2025-12-22T08:59", "2025-12-22_08AM"),
    ("2025-12-22T09:00", "2025-12-22_09_00AM"),
    # New names say when the report was made.
    ("2026-01-15T17:00", "2026-01-15_05_00PM"),
    ("2026-01-15T17:14", "2026-01-15_05_00PM"),
]


@pytest.mark.parametrize(("target", "name"), EXPECTED)
def test_the_fetcher_starts_with_the_newest_public_report(target: str, name: str) -> None:
    assert injury_report_filename(candidate_slots(et(target))[0]) == f"Injury-Report_{name}.pdf"


@pytest.mark.parametrize(("target", "name"), EXPECTED)
def test_the_newest_public_report_is_selected(conn: object, target: str, name: str) -> None:
    hour = et(target).astimezone(UTC).replace(minute=0)
    if et(target) >= et("2025-12-22T09:00"):
        store(conn, hour - timedelta(hours=1), hour, hour + timedelta(minutes=15))
    else:
        store(conn, *(hour - timedelta(hours=back) for back in (2, 1, 0)))
    selected = select_injury_report_as_of(conn, et(target))
    assert selected is not None
    assert selected.url == f"Injury-Report_{name}.pdf"


def test_a_report_that_is_not_public_yet_is_not_selected(conn: object) -> None:
    store(conn, et("2025-01-15T17:00"))
    assert select_injury_report_as_of(conn, et("2025-01-15T17:30")) is None
    assert select_injury_report_as_of(conn, et("2025-01-15T17:31")) is not None


@pytest.mark.parametrize(
    "name",
    [
        "2025-01-15T17:00",
        "2025-12-19T15:00",
        "2025-12-19T16:00",
        "2025-12-22T08:00",
        "2025-12-22T09:00",
    ],
)
def test_a_report_is_the_newest_one_from_the_moment_it_is_public(name: str) -> None:
    slot = et(name)
    assert candidate_slots(public_from(slot))[0] == slot
    assert candidate_slots(public_from(slot) - timedelta(microseconds=1))[0] < slot


def test_a_naive_time_is_refused() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        latest_public(datetime(2025, 1, 15, 17, 0))
