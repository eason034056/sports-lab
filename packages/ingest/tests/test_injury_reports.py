"""Official NBA injury PDF: ET filenames, 24h UTC fallback, archive, and upsert."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import pytest
from ingest.cli import main
from ingest.injury_reports import (
    InjuryReportClient,
    InjuryReportHttpError,
    candidate_slots,
    fetch_injury_report,
    injury_report_filename,
    injury_report_s3_key,
    injury_report_url,
)

ET = ZoneInfo("America/New_York")
REPO_ROOT = Path(__file__).resolve().parents[3]
_FIXTURES = Path(__file__).resolve().parent / "fixtures" / "synthetic"
PDF = (_FIXTURES / "injury_report.txt").read_bytes()
PDF_REVISED = (_FIXTURES / "injury_report_revised.txt").read_bytes()
BASE = "https://ak-static.cms.nba.com/referee/injury/"
SLOT = timedelta(minutes=15)
DAY = timedelta(hours=24)


class _S3:
    """Records PutObject calls. No network."""

    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    def put_object(self, **kwargs: object) -> None:
        self.calls.append(kwargs)


def _stamp(url: str) -> str:
    return url.rsplit("/", 1)[-1]


def _client(
    handler: Callable[[httpx.Request], httpx.Response],
    *,
    start: float = 500.0,
) -> tuple[InjuryReportClient, list[tuple[str, float]], list[float]]:
    """Build a client whose clock moves only when the injected sleeper runs."""
    now = {"t": start}
    requested: list[tuple[str, float]] = []
    sleeps: list[float] = []

    def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        now["t"] += seconds

    def wrapped(request: httpx.Request) -> httpx.Response:
        requested.append((str(request.url), now["t"]))
        return handler(request)

    client = InjuryReportClient(
        transport=httpx.MockTransport(wrapped),
        sleep=sleep,
        clock=lambda: now["t"],
    )
    return client, requested, sleeps


def _pdf_handler(body: bytes) -> Callable[[httpx.Request], httpx.Response]:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=body)

    return handler


def _fetch(
    conn: object,
    handler: Callable[[httpx.Request], httpx.Response],
    target: datetime,
    *,
    local_dir: Path | None = None,
    start: float = 500.0,
) -> tuple[object, _S3, list[tuple[str, float]], list[float]]:
    client, requested, sleeps = _client(handler, start=start)
    s3 = _S3()
    result = fetch_injury_report(
        target,
        client=client,
        s3_client=s3,
        bucket="raw-bucket",
        conn=conn,
        local_dir=local_dir,
    )
    client.close()
    return result, s3, requested, sleeps


def test_filename_uses_eastern_12_hour_clock() -> None:
    """HH is 01-12, MM is always two digits, and 12AM/12PM do not roll to 00."""
    cases = {
        datetime(2026, 1, 15, 0, 0, tzinfo=ET): "Injury-Report_2026-01-15_12_00AM.pdf",
        datetime(2026, 1, 15, 0, 15, tzinfo=ET): "Injury-Report_2026-01-15_12_15AM.pdf",
        datetime(2026, 1, 15, 1, 0, tzinfo=ET): "Injury-Report_2026-01-15_01_00AM.pdf",
        datetime(2026, 1, 15, 9, 5, tzinfo=ET): "Injury-Report_2026-01-15_09_05AM.pdf",
        datetime(2026, 1, 15, 11, 45, tzinfo=ET): "Injury-Report_2026-01-15_11_45AM.pdf",
        datetime(2026, 1, 15, 12, 0, tzinfo=ET): "Injury-Report_2026-01-15_12_00PM.pdf",
        datetime(2026, 1, 15, 12, 15, tzinfo=ET): "Injury-Report_2026-01-15_12_15PM.pdf",
        datetime(2026, 1, 15, 12, 30, tzinfo=ET): "Injury-Report_2026-01-15_12_30PM.pdf",
        datetime(2026, 1, 15, 13, 0, tzinfo=ET): "Injury-Report_2026-01-15_01_00PM.pdf",
        datetime(2026, 1, 15, 23, 45, tzinfo=ET): "Injury-Report_2026-01-15_11_45PM.pdf",
    }
    for instant, name in cases.items():
        assert injury_report_filename(instant) == name
        assert injury_report_url(instant) == BASE + name


def test_s3_key_uses_the_eastern_calendar_date() -> None:
    """The raw-bucket key uses the ET date, including a late UTC time on the previous ET date."""
    noon = datetime(2026, 1, 15, 17, 0, tzinfo=UTC)
    late = datetime(2026, 1, 15, 4, 45, tzinfo=UTC)
    assert injury_report_s3_key(noon) == (
        "nba/injury-reports/2026/01/15/Injury-Report_2026-01-15_12_00PM.pdf"
    )
    assert injury_report_filename(late) == "Injury-Report_2026-01-14_11_45PM.pdf"
    assert injury_report_s3_key(late).startswith("nba/injury-reports/2026/01/14/")


def test_naive_timestamp_is_rejected() -> None:
    naive = datetime(2026, 1, 15, 12, 0)
    with pytest.raises(ValueError, match="timezone-aware"):
        injury_report_url(naive)
    with pytest.raises(ValueError, match="timezone-aware"):
        candidate_slots(naive)


def test_slots_floor_to_the_current_quarter_hour_and_stop_at_24h() -> None:
    """An off-grid target uses the slot at or before T, and the walk is exactly 24 UTC hours."""
    target = datetime(2026, 6, 15, 18, 7, 59, tzinfo=UTC)
    slots = candidate_slots(target)
    start = datetime(2026, 6, 15, 18, 0, tzinfo=UTC)
    earliest = start - DAY
    assert slots[0] == start
    assert slots[-1] == earliest
    assert earliest - SLOT not in slots
    assert len(slots) == 97
    assert all(slots[index] > slots[index + 1] for index in range(len(slots) - 1))
    assert injury_report_filename(slots[0]) == "Injury-Report_2026-06-15_02_00PM.pdf"


def test_spring_forward_skips_the_missing_hour_without_a_gap_in_real_slots() -> None:
    """2026-03-08 02:00 ET does not exist. The UTC walk goes from 03:00 EDT back to 01:45 EST."""
    target = datetime(2026, 3, 8, 7, 30, tzinfo=UTC)
    names = [_stamp(injury_report_url(slot)) for slot in candidate_slots(target)]
    assert names[0] == "Injury-Report_2026-03-08_03_30AM.pdf"
    gap = names.index("Injury-Report_2026-03-08_03_00AM.pdf")
    assert names[gap + 1] == "Injury-Report_2026-03-08_01_45AM.pdf"
    march_8_hours = [
        name.split("_")[2] for name in names if name.startswith("Injury-Report_2026-03-08_")
    ]
    assert "02" not in march_8_hours
    assert names[-1] == "Injury-Report_2026-03-07_02_30AM.pdf"
    gap_time = datetime(2026, 3, 8, 2, 30, tzinfo=ET)
    assert injury_report_filename(gap_time) == "Injury-Report_2026-03-08_03_30AM.pdf"
    assert injury_report_filename(candidate_slots(gap_time)[0]) == (
        "Injury-Report_2026-03-08_03_30AM.pdf"
    )


def test_fall_back_repeats_the_wall_clock_once_and_does_not_loop() -> None:
    """The repeated 01:00 hour on 2026-11-01 shares one URL per minute and stays inside 24h."""
    target = datetime(2026, 11, 1, 6, 30, tzinfo=UTC)
    slots = candidate_slots(target)
    names = [_stamp(injury_report_url(slot)) for slot in slots]
    assert slots[0] == target
    assert names[0] == "Injury-Report_2026-11-01_01_30AM.pdf"
    for name in (
        "Injury-Report_2026-11-01_01_30AM.pdf",
        "Injury-Report_2026-11-01_01_15AM.pdf",
        "Injury-Report_2026-11-01_01_00AM.pdf",
        "Injury-Report_2026-11-01_01_45AM.pdf",
    ):
        assert names.count(name) == 1
    first_0100 = names.index("Injury-Report_2026-11-01_01_00AM.pdf")
    first_0145 = names.index("Injury-Report_2026-11-01_01_45AM.pdf")
    assert first_0100 < first_0145
    assert len(names) == len(set(names))
    assert all(slot >= target - DAY for slot in slots)
    assert target - DAY - SLOT not in slots
    assert all(slots[index] > slots[index + 1] for index in range(len(slots) - 1))


def test_exact_slot_is_archived_and_upserted(conn: object) -> None:
    """A 200 on the first slot stores that file and does not request an earlier one."""
    target = datetime(2026, 1, 15, 17, 0, tzinfo=UTC)
    result, s3, requested, sleeps = _fetch(conn, _pdf_handler(PDF), target)
    assert result.status == "ok"
    assert result.url == BASE + "Injury-Report_2026-01-15_12_00PM.pdf"
    assert result.published_at_et == target
    assert result.sha256 == hashlib.sha256(PDF).hexdigest()
    assert result.s3_key == ("nba/injury-reports/2026/01/15/Injury-Report_2026-01-15_12_00PM.pdf")
    assert result.parse_status == "ok"
    assert sleeps == []
    assert [url for url, _moment in requested] == [result.url]
    assert s3.calls == [
        {
            "Bucket": "raw-bucket",
            "Key": result.s3_key,
            "Body": PDF,
            "ContentType": "application/pdf",
        }
    ]
    row = conn.execute(  # type: ignore[attr-defined]
        """
        SELECT report_id, url, published_at_et, sha256, s3_key, parse_status
        FROM injury_reports
        """
    ).fetchone()
    assert row == {
        "report_id": result.report_id,
        "url": result.url,
        "published_at_et": target,
        "sha256": result.sha256,
        "s3_key": result.s3_key,
        "parse_status": "ok",
    }


def test_fallback_stops_at_the_first_published_slot(conn: object) -> None:
    """403 is missing. The next earlier slot is fetched once. The rest of the day is not scanned."""
    target = datetime(2026, 6, 15, 18, 0, tzinfo=UTC)
    wanted = BASE + "Injury-Report_2026-06-15_01_30PM.pdf"

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == wanted:
            return httpx.Response(200, content=PDF)
        return httpx.Response(403)

    result, s3, requested, sleeps = _fetch(conn, handler, target)
    urls = [url for url, _moment in requested]
    assert urls == [
        BASE + "Injury-Report_2026-06-15_02_00PM.pdf",
        BASE + "Injury-Report_2026-06-15_01_45PM.pdf",
        wanted,
    ]
    assert urls.count(BASE + "Injury-Report_2026-06-15_02_00PM.pdf") == 1
    assert result.status == "ok"
    assert result.url == wanted
    assert result.published_at_et == datetime(2026, 6, 15, 17, 30, tzinfo=UTC)
    assert result.s3_key.endswith("Injury-Report_2026-06-15_01_30PM.pdf")
    assert len(s3.calls) == 1
    assert sleeps
    assert all(pause >= 1.0 for pause in sleeps)
    moments = [moment for _url, moment in requested]
    assert moments[1] - moments[0] >= 1.0
    assert moments[2] - moments[1] >= 1.0
    stored = conn.execute("SELECT count(*) AS n FROM injury_reports").fetchone()  # type: ignore[attr-defined]
    assert stored["n"] == 1


def test_server_error_does_not_skip_ahead_to_an_older_file(conn: object) -> None:
    """A 500 is not a missing file, so the walk stops instead of archiving an earlier report."""
    target = datetime(2026, 6, 15, 18, 0, tzinfo=UTC)

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url).endswith("02_00PM.pdf"):
            return httpx.Response(500)
        return httpx.Response(200, content=PDF)

    with pytest.raises(InjuryReportHttpError) as exc:
        _fetch(conn, handler, target)
    assert exc.value.status == 500
    stored = conn.execute("SELECT count(*) AS n FROM injury_reports").fetchone()  # type: ignore[attr-defined]
    assert stored["n"] == 0


def test_not_found_is_missing_and_the_window_ends_at_24h(conn: object) -> None:
    """404 and 403 both mean unpublished. The slot 24h back is tried; the one before it is not."""
    target = datetime(2026, 6, 15, 18, 0, tzinfo=UTC)
    earliest = BASE + "Injury-Report_2026-06-14_02_00PM.pdf"
    too_old = BASE + "Injury-Report_2026-06-14_01_45PM.pdf"

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == earliest:
            return httpx.Response(200, content=PDF)
        if url.endswith("01_45PM.pdf") and "2026-06-15" in url:
            return httpx.Response(404)
        return httpx.Response(403)

    result, _s3, requested, _sleeps = _fetch(conn, handler, target)
    urls = [url for url, _moment in requested]
    assert result.url == earliest
    assert result.published_at_et == datetime(2026, 6, 14, 18, 0, tzinfo=UTC)
    assert earliest in urls
    assert too_old not in urls
    assert len(urls) == 97
    assert len(urls) == len(set(urls))


def test_repeat_run_keeps_one_row_and_refreshes_bytes(conn: object) -> None:
    """The same URL updates the existing injury_reports row instead of inserting a second one."""
    target = datetime(2026, 1, 15, 17, 0, tzinfo=UTC)
    first, s3_first, _requested, _sleeps = _fetch(conn, _pdf_handler(PDF), target)
    second, s3_second, _requested_again, _sleeps_again = _fetch(
        conn, _pdf_handler(PDF_REVISED), target
    )
    assert first.report_id == second.report_id
    assert second.sha256 == hashlib.sha256(PDF_REVISED).hexdigest()
    assert second.sha256 != first.sha256
    rows = conn.execute(  # type: ignore[attr-defined]
        "SELECT report_id, sha256, s3_key, parse_status, published_at_et FROM injury_reports"
    ).fetchall()
    assert len(rows) == 1
    assert rows[0]["sha256"] == second.sha256
    assert rows[0]["parse_status"] == "ok"
    assert rows[0]["s3_key"] == first.s3_key
    assert s3_first.calls[0]["Body"] == PDF
    assert s3_second.calls[0]["Body"] == PDF_REVISED
    assert s3_second.calls[0]["Key"] == s3_first.calls[0]["Key"]


def test_all_missing_does_not_insert_a_row(conn: object) -> None:
    target = datetime(2026, 1, 15, 17, 0, tzinfo=UTC)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403)

    result, s3, requested, _sleeps = _fetch(conn, handler, target)
    assert result.status == "missing"
    assert result.url is None
    assert result.sha256 is None
    assert result.s3_key is None
    assert result.parse_status is None
    assert s3.calls == []
    stored = conn.execute("SELECT count(*) AS n FROM injury_reports").fetchone()  # type: ignore[attr-defined]
    assert stored["n"] == 0
    assert len(requested) == len({url for url, _moment in requested})


def test_interval_below_one_second_is_rejected() -> None:
    with pytest.raises(ValueError, match="1.0"):
        InjuryReportClient(min_interval=0.25, transport=httpx.MockTransport(_pdf_handler(PDF)))


def test_existing_local_file_is_not_used_as_a_cache(conn: object, tmp_path: Path) -> None:
    """A file already on disk is not a substitute for the HTTP fetch."""
    target = datetime(2026, 1, 15, 17, 0, tzinfo=UTC)
    out = tmp_path / "injury"
    out.mkdir()
    stale = out / "Injury-Report_2026-01-15_12_00PM.pdf"
    stale.write_bytes(b"stale-local-bytes")
    result, _s3, requested, _sleeps = _fetch(conn, _pdf_handler(PDF), target, local_dir=out)
    assert len(requested) == 1
    assert result.sha256 == hashlib.sha256(PDF).hexdigest()
    assert stale.read_bytes() == PDF


def test_local_output_inside_the_checkout_is_refused(conn: object, tmp_path: Path) -> None:
    """Local mode must not create a file inside the git work tree, including via .. or a symlink."""
    target = datetime(2026, 1, 15, 17, 0, tzinfo=UTC)
    called = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        called["n"] += 1
        return httpx.Response(200, content=PDF)

    inside = REPO_ROOT / "_injury_probe"
    dotted = REPO_ROOT / "packages" / ".." / "_injury_probe_dot"
    link = tmp_path / "link-out"
    link.symlink_to(inside)
    try:
        for path in (inside, dotted, link):
            called["n"] = 0
            with pytest.raises(ValueError, match="git"):
                _fetch(conn, handler, target, local_dir=path)
            assert called["n"] == 0
        assert not inside.exists()
        assert not (REPO_ROOT / "_injury_probe_dot").exists()
    finally:
        inside.unlink(missing_ok=True)
        (REPO_ROOT / "_injury_probe_dot").unlink(missing_ok=True)
        link.unlink(missing_ok=True)


def test_cli_fetches_without_a_bdl_key_and_refuses_a_repo_path(
    conn: object, tmp_path: Path
) -> None:
    """The injury-report command archives to S3 and does not require the BallDontLie key."""
    out = tmp_path / "cli-out"
    now = {"t": 10.0}

    def sleep(seconds: float) -> None:
        now["t"] += seconds

    s3 = _S3()
    code = main(
        [
            "injury-report",
            "--at",
            "2026-01-15T17:00:00Z",
            "--s3-bucket",
            "raw-bucket",
            "--out",
            str(out),
        ],
        env={},
        connect=lambda: conn,
        s3_client=s3,
        transport=httpx.MockTransport(_pdf_handler(PDF)),
        sleep=sleep,
        monotonic=lambda: now["t"],
        commit=False,
    )
    assert code == 0
    assert (out / "Injury-Report_2026-01-15_12_00PM.pdf").read_bytes() == PDF
    assert s3.calls[0]["Bucket"] == "raw-bucket"
    stored = conn.execute("SELECT count(*) AS n FROM injury_reports").fetchone()  # type: ignore[attr-defined]
    assert stored["n"] == 1

    blocked = REPO_ROOT / "_injury_cli_probe"
    try:
        refused = main(
            [
                "injury-report",
                "--at",
                "2026-01-15T17:00:00Z",
                "--s3-bucket",
                "raw-bucket",
                "--out",
                str(blocked),
            ],
            env={},
            connect=lambda: conn,
            s3_client=_S3(),
            transport=httpx.MockTransport(_pdf_handler(PDF)),
            sleep=lambda _seconds: None,
            monotonic=lambda: 0.0,
            commit=False,
        )
        assert refused == 2
        assert not blocked.exists()
    finally:
        blocked.unlink(missing_ok=True)
