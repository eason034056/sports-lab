"""SPO-205: NBA injury PDF filenames and slots change at 2025-12-22 09:00 ET.

Through 2025-12-22 08:59 ET the league published hourly files named
``Injury-Report_YYYY-MM-DD_HHAM.pdf`` / ``HHPM.pdf``. Starting
2025-12-22 09:00 ET the files are every 15 minutes and named
``Injury-Report_YYYY-MM-DD_HH_MMAM.pdf`` / ``HH_MMPM.pdf``.
"""

from __future__ import annotations

import hashlib
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from ingest.injury_parse import parse_archived_injury_report, parse_injury_pdf
from ingest.injury_reports import (
    _floor_slot,
    _previous_slot,
    candidate_slots,
    injury_report_filename,
    injury_report_s3_key,
    injury_report_url,
)
from injury_pdf import PdfRow, build_injury_pdf

ET = ZoneInfo("America/New_York")
BASE = "https://ak-static.cms.nba.com/referee/injury/"
TRANSITION_DAY = date(2025, 12, 22)
TRANSITION_ET = datetime(2025, 12, 22, 9, 0, tzinfo=ET)
DAY = timedelta(hours=24)
QUARTER = timedelta(minutes=15)
HOUR = timedelta(hours=1)

LEGACY_DATES = (
    date(2021, 1, 15),
    date(2025, 1, 15),
    date(2025, 10, 21),
    date(2025, 12, 21),
)
CURRENT_DATES = (
    date(2026, 1, 15),
    date(2026, 12, 22),
)
TRANSITION_MORNING_CLOCKS = (
    (0, 0, "12AM"),
    (1, 0, "01AM"),
    (8, 0, "08AM"),
)
TRANSITION_AFTERNOON_CLOCKS = (
    (9, 0, "09_00AM"),
    (9, 15, "09_15AM"),
    (11, 0, "11_00AM"),
    (17, 0, "05_00PM"),
    (17, 15, "05_15PM"),
)
LEGACY_CLOCKS = (
    (11, 0, "11AM"),
    (13, 0, "01PM"),
    (17, 0, "05PM"),
    (20, 0, "08PM"),
    (0, 0, "12AM"),
    (12, 0, "12PM"),
)
CURRENT_CLOCKS = (
    (11, 0, "11_00AM"),
    (11, 15, "11_15AM"),
    (13, 0, "01_00PM"),
    (13, 15, "01_15PM"),
    (17, 0, "05_00PM"),
    (17, 15, "05_15PM"),
    (20, 0, "08_00PM"),
    (20, 15, "08_15PM"),
    (0, 0, "12_00AM"),
    (12, 0, "12_00PM"),
)


def _et(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=ET)


def _legacy_name(day: date, stamp: str) -> str:
    return f"Injury-Report_{day.isoformat()}_{stamp}.pdf"


def _current_name(day: date, stamp: str) -> str:
    return f"Injury-Report_{day.isoformat()}_{stamp}.pdf"


def _s3_key(day: date, filename: str) -> str:
    return f"nba/injury-reports/{day:%Y}/{day:%m}/{day:%d}/{filename}"


def _clock(name: str) -> str:
    """Return the HH / HH_MM clock token from an injury-report filename."""
    return name.removesuffix(".pdf").split("_", 2)[-1]


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _insert_report(
    conn: object,
    *,
    url: str,
    published: datetime,
    sha: str,
    key: str,
) -> int:
    row = conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO injury_reports (url, published_at_et, sha256, s3_key, parse_status)
        VALUES (%(url)s, %(published)s, %(sha)s, %(key)s, %(status)s)
        RETURNING report_id
        """,
        {
            "url": url,
            "published": published,
            "sha": sha,
            "key": key,
            "status": "ok",
        },
    ).fetchone()
    return int(row["report_id"])


def test_legacy_filename_url_and_s3_key_omit_minutes() -> None:
    """Times before 2025-12-22 09:00 ET use hourly HHAM/HHPM names with no underscore."""
    for day in LEGACY_DATES:
        assert day < TRANSITION_DAY
        for hour, minute, stamp in LEGACY_CLOCKS:
            instant = _et(day, hour, minute)
            name = _legacy_name(day, stamp)
            assert injury_report_filename(instant) == name
            assert injury_report_url(instant) == BASE + name
            assert injury_report_s3_key(instant) == _s3_key(day, name)
            assert "_" not in stamp
            assert "0500PM" not in name
            assert "05_00PM" not in name


def test_current_filename_url_and_s3_key_use_underscored_minutes() -> None:
    """Times on and after 2025-12-22 09:00 ET use HH_MMAM/HH_MMPM names."""
    for day in CURRENT_DATES:
        assert day > TRANSITION_DAY
        for hour, minute, stamp in CURRENT_CLOCKS:
            instant = _et(day, hour, minute)
            name = _current_name(day, stamp)
            assert injury_report_filename(instant) == name
            assert injury_report_url(instant) == BASE + name
            assert injury_report_s3_key(instant) == _s3_key(day, name)
            assert "_" in stamp


def test_transition_morning_keeps_hourly_names_until_0900_et() -> None:
    """2025-12-22 00:00-08:59 ET still uses hourly names; 09:00 ET starts 15-minute names."""
    day = TRANSITION_DAY
    for hour, minute, stamp in TRANSITION_MORNING_CLOCKS:
        instant = _et(day, hour, minute)
        assert instant < TRANSITION_ET
        name = _legacy_name(day, stamp)
        assert injury_report_filename(instant) == name
        assert injury_report_url(instant) == BASE + name
        assert injury_report_s3_key(instant) == _s3_key(day, name)
        assert "_" not in stamp
    for hour, minute, stamp in TRANSITION_AFTERNOON_CLOCKS:
        instant = _et(day, hour, minute)
        assert instant >= TRANSITION_ET
        name = _current_name(day, stamp)
        assert injury_report_filename(instant) == name
        assert injury_report_url(instant) == BASE + name
        assert injury_report_s3_key(instant) == _s3_key(day, name)
        assert "_" in stamp
    assert injury_report_filename(_et(day, 8, 0)) == "Injury-Report_2025-12-22_08AM.pdf"
    assert injury_report_filename(_et(day, 8, 45)) == "Injury-Report_2025-12-22_08AM.pdf"
    assert injury_report_filename(_et(day, 9, 0)) == "Injury-Report_2025-12-22_09_00AM.pdf"


def test_floor_slot_and_previous_slot_switch_at_0900_et() -> None:
    """08:45 ET floors to 08:00; 09:00 steps back to the hourly 08:00 slot."""
    morning = _et(TRANSITION_DAY, 8, 45).astimezone(UTC)
    cutoff = _et(TRANSITION_DAY, 9, 0).astimezone(UTC)
    later = _et(TRANSITION_DAY, 9, 15).astimezone(UTC)
    assert _floor_slot(morning) == _et(TRANSITION_DAY, 8, 0).astimezone(UTC)
    assert _floor_slot(cutoff) == cutoff
    assert _previous_slot(cutoff) == _et(TRANSITION_DAY, 8, 0).astimezone(UTC)
    assert _previous_slot(later) == cutoff
    assert injury_report_filename(_floor_slot(morning)) == "Injury-Report_2025-12-22_08AM.pdf"
    assert injury_report_filename(cutoff) == "Injury-Report_2025-12-22_09_00AM.pdf"


def test_legacy_off_hour_instant_still_uses_the_hourly_filename() -> None:
    """A 17:07 ET instant on 2025-12-21 still names the 05PM file."""
    instant = _et(date(2025, 12, 21), 17, 7)
    assert injury_report_filename(instant) == "Injury-Report_2025-12-21_05PM.pdf"
    assert injury_report_s3_key(instant) == (
        "nba/injury-reports/2025/12/21/Injury-Report_2025-12-21_05PM.pdf"
    )


def test_legacy_slots_are_hourly_and_cover_the_24h_window() -> None:
    """Before the transition, candidate_slots emits only :00 Eastern hours."""
    target = _et(date(2025, 12, 21), 17, 50)
    slots = candidate_slots(target)
    start = _et(date(2025, 12, 21), 17, 0).astimezone(UTC)
    earliest = start - DAY
    assert slots[0] == start
    assert slots[-1] == earliest
    assert earliest - HOUR not in slots
    assert len(slots) == 25
    assert all(slot.astimezone(ET).minute == 0 for slot in slots)
    assert all(slots[index] - slots[index + 1] == HOUR for index in range(len(slots) - 1))
    names = [injury_report_filename(slot) for slot in slots]
    assert names[0] == "Injury-Report_2025-12-21_05PM.pdf"
    assert names[-1] == "Injury-Report_2025-12-20_05PM.pdf"
    assert all(name.endswith(("AM.pdf", "PM.pdf")) for name in names)
    assert all("_" not in _clock(name) for name in names)
    quarter_hour_slots = candidate_slots(_et(date(2026, 6, 15), 14, 0))
    assert len(slots) * 4 - 3 == len(quarter_hour_slots)


def test_current_slots_are_every_15_minutes() -> None:
    """When the whole 24h window is after 2025-12-22 09:00 ET, slots stay on the 15-minute grid."""
    day = date(2026, 12, 22)
    target = _et(day, 17, 7)
    slots = candidate_slots(target)
    start = _et(day, 17, 0).astimezone(UTC)
    earliest = start - DAY
    assert slots[0] == start
    assert slots[-1] == earliest
    assert earliest - QUARTER not in slots
    assert len(slots) == 97
    assert all(slot.astimezone(ET).minute % 15 == 0 for slot in slots)
    names = [injury_report_filename(slot) for slot in slots]
    assert names[0] == "Injury-Report_2026-12-22_05_00PM.pdf"
    assert names[-1] == "Injury-Report_2026-12-21_05_00PM.pdf"
    assert all("_" in _clock(name) for name in names)


def test_transition_day_lookback_mixes_quarter_hour_and_hourly_slots() -> None:
    """2025-12-22 afternoon uses 15-minute slots from 09:00 ET, and earlier hours stay hourly."""
    target = _et(date(2025, 12, 22), 17, 7)
    slots = candidate_slots(target)
    start = _et(date(2025, 12, 22), 17, 0).astimezone(UTC)
    earliest = start - DAY
    assert slots[0] == start
    assert slots[-1] == earliest
    names = [injury_report_filename(slot) for slot in slots]
    assert names[0] == "Injury-Report_2025-12-22_05_00PM.pdf"
    assert names[-1] == "Injury-Report_2025-12-21_05PM.pdf"
    current = [slot for slot in slots if slot.astimezone(ET) >= TRANSITION_ET]
    legacy = [slot for slot in slots if slot.astimezone(ET) < TRANSITION_ET]
    assert len(current) == 33
    assert len(legacy) == 16
    assert all(slot.astimezone(ET).minute % 15 == 0 for slot in current)
    assert all(slot.astimezone(ET).minute == 0 for slot in legacy)
    assert all("_" in _clock(injury_report_filename(slot)) for slot in current)
    assert all("_" not in _clock(injury_report_filename(slot)) for slot in legacy)
    assert "Injury-Report_2025-12-22_09_00AM.pdf" in names
    assert "Injury-Report_2025-12-22_08AM.pdf" in names
    assert "Injury-Report_2025-12-22_08_45AM.pdf" not in names
    assert "Injury-Report_2025-12-22_09AM.pdf" not in names


def test_lookback_across_the_transition_switches_slot_width_and_filename() -> None:
    """A 09:10 ET target walks 09:00 as 15-minute, then 08:00 as hourly."""
    target = _et(date(2025, 12, 22), 9, 10)
    slots = candidate_slots(target)
    names = [injury_report_filename(slot) for slot in slots]
    assert names[0] == "Injury-Report_2025-12-22_09_00AM.pdf"
    assert names[1] == "Injury-Report_2025-12-22_08AM.pdf"
    assert "Injury-Report_2025-12-22_08_45AM.pdf" not in names
    assert "Injury-Report_2025-12-22_09AM.pdf" not in names
    assert "Injury-Report_2025-12-22_12AM.pdf" in names
    assert "Injury-Report_2025-12-22_12_00AM.pdf" not in names
    assert "Injury-Report_2025-12-22_01_00AM.pdf" not in names
    current = [slot for slot in slots if slot.astimezone(ET) >= TRANSITION_ET]
    legacy = [slot for slot in slots if slot.astimezone(ET) < TRANSITION_ET]
    assert current == [_et(TRANSITION_DAY, 9, 0).astimezone(UTC)]
    assert legacy
    assert all(slot.astimezone(ET).minute % 15 == 0 for slot in current)
    assert all(slot.astimezone(ET).minute == 0 for slot in legacy)
    urls = [injury_report_url(slot) for slot in slots]
    assert urls == [BASE + name for name in names]
    keys = [injury_report_s3_key(slot) for slot in slots]
    assert keys[0] == "nba/injury-reports/2025/12/22/Injury-Report_2025-12-22_09_00AM.pdf"
    assert keys[1] == "nba/injury-reports/2025/12/22/Injury-Report_2025-12-22_08AM.pdf"


def test_morning_target_on_transition_day_stays_hourly() -> None:
    """A 01:50 ET target on 2025-12-22 still uses hourly slots and names."""
    target = _et(date(2025, 12, 22), 1, 50)
    slots = candidate_slots(target)
    names = [injury_report_filename(slot) for slot in slots]
    assert names[0] == "Injury-Report_2025-12-22_01AM.pdf"
    assert "Injury-Report_2025-12-22_12AM.pdf" in names
    assert "Injury-Report_2025-12-22_01_00AM.pdf" not in names
    assert "Injury-Report_2025-12-22_12_00AM.pdf" not in names
    assert "Injury-Report_2025-12-22_12_45AM.pdf" not in names
    assert all(slot.astimezone(ET).minute == 0 for slot in slots)
    assert all("_" not in _clock(name) for name in names)


def test_backfill_urls_follow_the_same_filename_eras() -> None:
    """Snapshot instants used by injury backfill resolve to the era's real URL."""
    legacy_tip = datetime(2021, 1, 16, 0, 0, tzinfo=UTC)
    current_tip = datetime(2026, 12, 20, 0, 0, tzinfo=UTC)
    for hours in (12, 6, 3, 1):
        legacy_target = legacy_tip - timedelta(hours=hours)
        current_target = current_tip - timedelta(hours=hours)
        legacy_slots = candidate_slots(legacy_target)
        current_slots = candidate_slots(current_target)
        assert legacy_slots
        assert current_slots
        assert all(slot.astimezone(ET).minute == 0 for slot in legacy_slots)
        assert all(slot.astimezone(ET).minute % 15 == 0 for slot in current_slots)
        legacy_url = injury_report_url(legacy_slots[0])
        current_url = injury_report_url(current_slots[0])
        assert legacy_url.startswith(BASE + "Injury-Report_")
        assert current_url.startswith(BASE + "Injury-Report_")
        assert legacy_url.endswith(("AM.pdf", "PM.pdf"))
        assert "_" not in _clock(legacy_url.rsplit("/", 1)[-1])
        assert "_" in _clock(current_url.rsplit("/", 1)[-1])
        assert "0500" not in legacy_url
        assert "0500" not in current_url

    morning = candidate_slots(_et(TRANSITION_DAY, 8, 46))
    afternoon = candidate_slots(_et(TRANSITION_DAY, 9, 10))
    assert injury_report_filename(morning[0]) == "Injury-Report_2025-12-22_08AM.pdf"
    assert all(
        slot.astimezone(ET) < TRANSITION_ET or slot.astimezone(ET).minute % 15 == 0
        for slot in afternoon
    )
    before = [slot for slot in afternoon if slot.astimezone(ET) < TRANSITION_ET]
    after = [slot for slot in afternoon if slot.astimezone(ET) >= TRANSITION_ET]
    assert before
    assert after
    assert all(slot.astimezone(ET).minute == 0 for slot in before)
    assert all("_" not in _clock(injury_report_filename(slot)) for slot in before)
    assert all("_" in _clock(injury_report_filename(slot)) for slot in after)


def test_parser_reads_pdfs_archived_under_both_filename_eras(conn: object, tmp_path: Path) -> None:
    """parse_injury_pdf and parse_archived_injury_report accept both key styles."""
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO teams (team_id, abbreviation, full_name) VALUES
            (1, 'BOS', 'Boston Celtics')
        """
    )
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO players (player_id, first_name, last_name, full_name, team_id)
        VALUES (10, 'Jayson', 'Tatum', 'Jayson Tatum', 1)
        """
    )
    cases = (
        (
            datetime(2025, 12, 21, 22, 0, tzinfo=UTC),
            "https://ak-static.cms.nba.com/referee/injury/Injury-Report_2025-12-21_05PM.pdf",
            "nba/injury-reports/2025/12/21/Injury-Report_2025-12-21_05PM.pdf",
            "Injury Report: 12/21/2025 05:00 PM",
        ),
        (
            datetime(2025, 12, 22, 22, 0, tzinfo=UTC),
            "https://ak-static.cms.nba.com/referee/injury/Injury-Report_2025-12-22_05_00PM.pdf",
            "nba/injury-reports/2025/12/22/Injury-Report_2025-12-22_05_00PM.pdf",
            "Injury Report: 12/22/2025 05:00 PM",
        ),
        (
            datetime(2026, 12, 22, 22, 0, tzinfo=UTC),
            "https://ak-static.cms.nba.com/referee/injury/Injury-Report_2026-12-22_05_00PM.pdf",
            "nba/injury-reports/2026/12/22/Injury-Report_2026-12-22_05_00PM.pdf",
            "Injury Report: 12/22/2026 05:00 PM",
        ),
    )
    for published, url, key, title in cases:
        pdf = build_injury_pdf(
            rows=[
                PdfRow(
                    published.astimezone(ET).strftime("%m/%d/%Y"),
                    "07:00 (ET)",
                    "NYK@BOS",
                    "Boston Celtics",
                    "Jayson Tatum",
                    "Out",
                    "Knee",
                )
            ],
            title=title,
        )
        parsed = parse_injury_pdf(pdf)
        assert len(parsed) == 1
        assert parsed[0].player_name == "Jayson Tatum"
        assert parsed[0].status == "Out"
        path = tmp_path / Path(key).name
        path.write_bytes(pdf)
        report_id = _insert_report(
            conn,
            url=url,
            published=published,
            sha=_sha(pdf),
            key=key,
        )
        outcome = parse_archived_injury_report(conn, report_id, local_path=path)
        assert outcome.parse_status == "ok"
        assert outcome.stored == 1
        stored = conn.execute(  # type: ignore[attr-defined]
            """
            SELECT player_raw, player_id, status
            FROM injury_report_rows
            WHERE report_id = %(report_id)s
            """,
            {"report_id": report_id},
        ).fetchone()
        assert stored == {"player_raw": "Jayson Tatum", "player_id": 10, "status": "Out"}
