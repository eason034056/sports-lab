"""Training rows and live rows use an injury report only once it was public."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from features.builder import _Archive, _report_as_of
from ingest.injury_parse import select_injury_report_as_of
from ingest.injury_reports import ET, injury_report_filename

DAY = datetime(2025, 1, 15, tzinfo=ET)
CHANGE = datetime(2025, 12, 22, 9, 0, tzinfo=ET)


def test_training_rows_do_not_see_a_report_before_it_was_public() -> None:
    named = DAY.replace(hour=17)
    reports = [
        {"report_id": number, "published_at_et": time}
        for number, time in enumerate((named - timedelta(hours=1), named))
    ]
    for minutes, expected in ((0, 0), (30, 0), (31, 1), (59, 1)):
        selected = _report_as_of(reports, named + timedelta(minutes=minutes))
        assert selected is not None
        assert selected["report_id"] == expected


@pytest.mark.parametrize(
    "around", [DAY.replace(hour=17), datetime(2025, 12, 19, 16, tzinfo=ET), CHANGE]
)
def test_training_and_live_rows_use_the_same_report(conn: object, around: datetime) -> None:
    for step in range(-12, 13):
        time = around + timedelta(minutes=15 * step)
        if time < CHANGE and time.minute:
            continue
        conn.execute(  # type: ignore[attr-defined]
            """
            INSERT INTO injury_reports (url, published_at_et, sha256, s3_key, parse_status)
            VALUES (%(name)s, %(time)s, 'sha', %(name)s, 'ok')
            """,
            {"name": injury_report_filename(time), "time": time},
        )
    archive = _Archive.load(conn)
    for minute in range(-120, 181):
        as_of = around + timedelta(minutes=minute)
        batched, live = (
            _report_as_of(archive.reports, as_of),
            select_injury_report_as_of(conn, as_of),
        )
        assert batched is not None and live is not None
        assert batched["report_id"] == live.report_id
