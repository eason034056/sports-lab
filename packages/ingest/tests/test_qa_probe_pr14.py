"""Regression coverage for the three SPO-186 QA findings on PR 14.

Two games that share one PDF must download each URL once. The fall-back
hour must keep the earlier publication time. A Postgres error on one
snapshot must roll back to a savepoint and leave the connection usable.
"""

from __future__ import annotations

import json
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
from ingest.injury_parse import select_injury_report_as_of
from ingest.injury_reports import candidate_slots, injury_report_url
from injury_pdf import PdfRow, build_injury_pdf
from test_injury_backfill import (
    TIP_2021,
    _Clock,
    _counts,
    _insert_game,
    _paths,
    _run,
    _seed_roster,
)

ONE = build_injury_pdf(
    rows=[
        PdfRow(
            "01/15/2021",
            "07:00 (ET)",
            "NYK@BOS",
            "Boston Celtics",
            "Jayson Tatum",
            "Out",
            "Knee",
        )
    ]
)
FALLBACK_EARLY = datetime(2021, 11, 7, 5, 0, tzinfo=UTC)
FALLBACK_LATE = datetime(2021, 11, 7, 6, 0, tzinfo=UTC)
TARGET_EARLY = datetime(2021, 11, 7, 5, 40, tzinfo=UTC)
TARGET_LATE = datetime(2021, 11, 7, 6, 40, tzinfo=UTC)


class _SqlFault:
    """Raise a real Postgres error the first time ``needle`` is executed.

    ``commit`` counts calls and does not commit, so the test transaction can
    still roll back. The raised statement is ``SELECT 1/0``, which aborts the
    open transaction until the backfill rolls back to its savepoint.
    """

    def __init__(self, conn: object, needle: str) -> None:
        self._conn = conn
        self._needle = needle
        self._armed = True
        self.commits = 0

    def execute(self, query: object, params: object = None, **kwargs: object) -> object:
        """Run ``query``, or ``SELECT 1/0`` the first time it contains ``needle``."""
        sql = query if isinstance(query, str) else str(query)
        if self._armed and self._needle in sql:
            self._armed = False
            return self._conn.execute("SELECT 1/0")  # type: ignore[attr-defined]
        if params is None:
            return self._conn.execute(query, **kwargs)  # type: ignore[attr-defined]
        return self._conn.execute(query, params, **kwargs)  # type: ignore[attr-defined]

    def commit(self) -> None:
        """Record a commit without ending the test transaction."""
        self.commits += 1


def _gaps(clock: _Clock) -> list[float]:
    stamps = [stamp for _url, stamp in clock.requested]
    return [later - earlier for earlier, later in zip(stamps, stamps[1:], strict=False)]


def _completed(checkpoint: Path) -> set[tuple[int, str]]:
    payload = json.loads(checkpoint.read_text(encoding="utf-8"))
    return {(int(item["game_id"]), str(item["snapshot_point"])) for item in payload["completed"]}


def test_shared_pdf_is_requested_once_across_snapshot_horizons(
    conn: object, tmp_path: Path
) -> None:
    """Eight snapshot points that share one PDF download that URL once."""
    _seed_roster(conn)
    tip_a = TIP_2021
    tip_b = TIP_2021 + timedelta(minutes=30)
    _insert_game(conn, 1, "2020-21", tip_a)
    _insert_game(conn, 2, "2020-21", tip_b)
    shared = injury_report_url(candidate_slots(tip_a - timedelta(hours=12))[0])
    report_path, checkpoint_path = _paths(tmp_path)
    clock = _Clock()

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == shared:
            return httpx.Response(200, content=ONE)
        return httpx.Response(404)

    report = _run(
        conn,
        clock,
        handler,
        report_path,
        checkpoint_path,
        seasons=["2020-21"],
    )
    assert max(Counter(clock.urls).values()) == 1
    assert clock.urls.count(shared) == 1
    assert clock.sleeps
    assert min(clock.sleeps) >= 1.0
    assert min(_gaps(clock)) >= 1.0
    assert _counts(conn) == (1, 1)
    season = report["seasons"][0]  # type: ignore[index]
    assert season["snapshot_points_fetched"] == 8
    assert season["unique_pdfs_fetched"] == 1
    assert season["parsed_rows"] == 1
    assert season["snapshot_points_failed"] == 0
    assert report["errors"] == []


def test_fallback_hour_keeps_the_earlier_published_at(conn: object, tmp_path: Path) -> None:
    """05:40 UTC still sees the PDF after the 06:40 UTC snapshot reuses it."""
    _seed_roster(conn)
    _insert_game(conn, 1, "2021-22", TARGET_EARLY + timedelta(hours=1))
    _insert_game(conn, 2, "2021-22", TARGET_LATE + timedelta(hours=1))
    shared = injury_report_url(FALLBACK_EARLY)
    assert injury_report_url(FALLBACK_LATE) == shared
    report_path, checkpoint_path = _paths(tmp_path)
    clock = _Clock()

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == shared:
            return httpx.Response(200, content=ONE)
        return httpx.Response(404)

    _run(
        conn,
        clock,
        handler,
        report_path,
        checkpoint_path,
        seasons=["2021-22"],
    )
    assert clock.urls.count(shared) == 1
    early = select_injury_report_as_of(conn, TARGET_EARLY)
    late = select_injury_report_as_of(conn, TARGET_LATE)
    assert early is not None
    assert late is not None
    assert early.report_id == late.report_id
    assert shared in early.url
    assert early.published_at.astimezone(UTC) == FALLBACK_EARLY
    stored = conn.execute(  # type: ignore[attr-defined]
        "SELECT published_at_et FROM injury_reports"
    ).fetchone()
    assert stored["published_at_et"].astimezone(UTC) == FALLBACK_EARLY
    assert _counts(conn)[0] == 1


def test_fetch_database_error_rolls_back_and_continues(conn: object, tmp_path: Path) -> None:
    """A failed insert on the first snapshot does not abort later games."""
    _seed_roster(conn)
    _insert_game(conn, 1, "2020-21", TIP_2021)
    _insert_game(conn, 2, "2020-21", TIP_2021)
    first = injury_report_url(candidate_slots(TIP_2021 - timedelta(hours=12))[0])
    report_path, checkpoint_path = _paths(tmp_path)
    clock = _Clock()
    fault = _SqlFault(conn, "INSERT INTO injury_reports")

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=ONE)

    report = _run(
        fault,
        clock,
        handler,
        report_path,
        checkpoint_path,
        seasons=["2020-21"],
        commit=True,
    )
    errors = report["errors"]
    assert isinstance(errors, list)
    assert len(errors) == 1
    assert errors[0]["kind"] == "fetch"
    assert errors[0]["game_id"] == 1
    assert errors[0]["snapshot_point"] == "12h"
    assert "division by zero" in str(errors[0]["detail"])
    assert clock.urls.count(first) == 2
    assert (1, "12h") not in _completed(checkpoint_path)
    assert (2, "12h") in _completed(checkpoint_path)
    assert fault.commits == 4
    assert _counts(conn) == (4, 4)
    games = conn.execute("SELECT count(*) AS n FROM games").fetchone()["n"]  # type: ignore[attr-defined]
    assert games == 2
    alive = conn.execute("SELECT 1").fetchone()  # type: ignore[attr-defined]
    assert alive is not None


def test_parse_database_error_rolls_back_to_savepoint(conn: object, tmp_path: Path) -> None:
    """A parse error undoes that snapshot and still stores later rows."""
    _seed_roster(conn)
    _insert_game(conn, 1, "2020-21", TIP_2021)
    failed_url = injury_report_url(candidate_slots(TIP_2021 - timedelta(hours=12))[0])
    report_path, checkpoint_path = _paths(tmp_path)
    clock = _Clock()
    fault = _SqlFault(conn, "DELETE FROM injury_report_rows")

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=ONE)

    report = _run(
        fault,
        clock,
        handler,
        report_path,
        checkpoint_path,
        seasons=["2020-21"],
        commit=False,
    )
    errors = report["errors"]
    assert isinstance(errors, list)
    assert len(errors) == 1
    assert errors[0]["kind"] == "parse"
    assert errors[0]["game_id"] == 1
    assert errors[0]["snapshot_point"] == "12h"
    assert "division by zero" in str(errors[0]["detail"])
    assert fault.commits == 0
    assert (1, "12h") not in _completed(checkpoint_path)
    assert {(1, "6h"), (1, "3h"), (1, "1h")} <= _completed(checkpoint_path)
    stored = {
        row["url"]
        for row in conn.execute("SELECT url FROM injury_reports").fetchall()  # type: ignore[attr-defined]
    }
    assert failed_url not in stored
    assert len(stored) == 3
    assert _counts(conn) == (3, 3)
    games = conn.execute("SELECT count(*) AS n FROM games").fetchone()["n"]  # type: ignore[attr-defined]
    players = conn.execute("SELECT count(*) AS n FROM players").fetchone()["n"]  # type: ignore[attr-defined]
    assert games == 1
    assert players == 1
    alive = conn.execute("SELECT 1").fetchone()  # type: ignore[attr-defined]
    assert alive is not None


def test_resume_keeps_fallback_published_at(conn: object, tmp_path: Path) -> None:
    """A resumed 06:40 UTC snapshot reuses the PDF stored at 05:00 UTC."""
    _seed_roster(conn)
    _insert_game(conn, 1, "2021-22", TARGET_EARLY + timedelta(hours=1))
    shared = injury_report_url(FALLBACK_EARLY)
    assert injury_report_url(FALLBACK_LATE) == shared
    report_path, checkpoint_path = _paths(tmp_path)

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == shared:
            return httpx.Response(200, content=ONE)
        return httpx.Response(404)

    first_clock = _Clock()
    _run(
        conn,
        first_clock,
        handler,
        report_path,
        checkpoint_path,
        seasons=["2021-22"],
    )
    assert first_clock.urls.count(shared) == 1
    assert (1, "1h") in _completed(checkpoint_path)
    before = conn.execute(  # type: ignore[attr-defined]
        "SELECT report_id, published_at_et FROM injury_reports"
    ).fetchone()
    assert before["published_at_et"].astimezone(UTC) == FALLBACK_EARLY

    _insert_game(conn, 2, "2021-22", TARGET_LATE + timedelta(hours=1))
    second_clock = _Clock()
    _run(
        conn,
        second_clock,
        handler,
        report_path,
        checkpoint_path,
        seasons=["2021-22"],
    )
    assert second_clock.urls.count(shared) == 0
    after = conn.execute(  # type: ignore[attr-defined]
        "SELECT report_id, published_at_et FROM injury_reports"
    ).fetchone()
    assert after["report_id"] == before["report_id"]
    assert after["published_at_et"].astimezone(UTC) == FALLBACK_EARLY
    early = select_injury_report_as_of(conn, TARGET_EARLY)
    late = select_injury_report_as_of(conn, TARGET_LATE)
    assert early is not None
    assert late is not None
    assert early.report_id == late.report_id == before["report_id"]
    assert shared in early.url
    assert early.published_at.astimezone(UTC) == FALLBACK_EARLY
    assert _counts(conn)[0] == 1


def test_later_fallback_reuses_row_after_earlier_404(conn: object, tmp_path: Path) -> None:
    """A 404 at 05:40 UTC does not hide the 06:00 UTC row from 06:40 UTC."""
    _seed_roster(conn)
    _insert_game(conn, 1, "2021-22", TARGET_EARLY + timedelta(hours=1))
    _insert_game(conn, 2, "2021-22", TARGET_LATE + timedelta(hours=1))
    shared = injury_report_url(FALLBACK_LATE)
    assert injury_report_url(FALLBACK_EARLY) == shared
    inserted = conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO injury_reports (url, published_at_et, sha256, s3_key, parse_status)
        VALUES (%s, %s, %s, %s, 'ok')
        RETURNING report_id
        """,
        (shared, FALLBACK_LATE, "stored-sha", "nba/injury-reports/stored.pdf"),
    ).fetchone()
    report_id = int(inserted["report_id"])
    report_path, checkpoint_path = _paths(tmp_path)
    clock = _Clock()

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(404)

    _run(
        conn,
        clock,
        handler,
        report_path,
        checkpoint_path,
        seasons=["2021-22"],
    )
    assert clock.urls.count(shared) == 1
    payload = json.loads(checkpoint_path.read_text(encoding="utf-8"))
    by_point = {(item["game_id"], item["snapshot_point"]): item for item in payload["completed"]}
    assert by_point[(1, "1h")]["outcome"] == "missing"
    reused = by_point[(2, "1h")]
    assert reused["outcome"] == "fetched"
    assert reused["url"] == shared
    assert reused["report_id"] == report_id
    stored = conn.execute(  # type: ignore[attr-defined]
        "SELECT report_id, published_at_et FROM injury_reports"
    ).fetchone()
    assert stored["report_id"] == report_id
    assert stored["published_at_et"].astimezone(UTC) == FALLBACK_LATE
    assert select_injury_report_as_of(conn, TARGET_EARLY) is None
    late = select_injury_report_as_of(conn, TARGET_LATE)
    assert late is not None
    assert late.report_id == report_id
    assert late.url == shared
    assert late.published_at.astimezone(UTC) == FALLBACK_LATE


def test_a_shared_name_is_not_reused_before_its_report_was_public(
    conn: object, tmp_path: Path
) -> None:
    """The row of 06:00 UTC was public at 06:31, so a 06:20 snapshot does not get it."""
    _seed_roster(conn)
    target = FALLBACK_LATE + timedelta(minutes=20)
    _insert_game(conn, 1, "2021-22", target + timedelta(hours=1))
    shared = injury_report_url(FALLBACK_LATE)
    assert injury_report_url(candidate_slots(target)[0]) == shared
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO injury_reports (url, published_at_et, sha256, s3_key, parse_status)
        VALUES (%s, %s, 'stored-sha', 'stored.pdf', 'ok')
        """,
        (shared, FALLBACK_LATE),
    )
    report_path, checkpoint_path = _paths(tmp_path)
    clock = _Clock()
    _run(
        conn,
        clock,
        lambda _request: httpx.Response(404),
        report_path,
        checkpoint_path,
        seasons=["2021-22"],
    )
    payload = json.loads(checkpoint_path.read_text(encoding="utf-8"))
    outcomes = {item["snapshot_point"]: item["outcome"] for item in payload["completed"]}
    assert outcomes["1h"] == "missing"
