"""Historical injury PDFs at each game's snapshot, then a report outside the repo.

The HTTP clock and sleeper are injected, so the one-second gap is checked
without waiting. PDFs are built in memory. Nothing under the checkout is a
cache, and the report path is refused when it sits inside the work tree.
"""

from __future__ import annotations

import hashlib
import inspect
import json
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import pytest
from dispatcher.points import POINT_HOURS as DISPATCH_HOURS
from dispatcher.points import SNAPSHOT_POINTS as DISPATCH_POINTS
from dispatcher.points import target_at
from ingest.cli import main
from ingest.injury_backfill import (
    DEFAULT_CHECKPOINT_PATH,
    DEFAULT_REPORT_PATH,
    MATCH_TARGET,
    MIN_REQUEST_INTERVAL,
    POINT_HOURS,
    SNAPSHOT_POINTS,
    BackfillError,
    CheckpointRecord,
    GameTip,
    SnapshotNeed,
    build_backfill_report,
    run_backfill,
    seasons_through,
    snapshot_needs,
)
from ingest.injury_reports import MIN_REQUEST_INTERVAL as FETCH_MIN
from ingest.injury_reports import candidate_slots, injury_report_url
from ingest.schedule import path_inside_repository
from injury_pdf import PdfRow, build_injury_pdf

ET = ZoneInfo("America/New_York")
REPO_ROOT = Path(__file__).resolve().parents[3]
ON = date(2026, 12, 12)
GENERATED = datetime(2026, 12, 12, 15, 0, tzinfo=UTC)
TIP_2021 = datetime(2021, 1, 16, 0, 0, tzinfo=UTC)
TIP_2026 = datetime(2026, 12, 20, 0, 0, tzinfo=UTC)
TIP_2019 = datetime(2020, 1, 15, 0, 0, tzinfo=UTC)
TIP_FEB = datetime(2021, 2, 16, 0, 0, tzinfo=UTC)
LEAD_HOURS = (12, 6, 3, 1)

RICH = build_injury_pdf(
    rows=[
        PdfRow(
            "01/15/2021", "07:00 (ET)", "NYK@BOS", "Boston Celtics", "Jayson Tatum", "Out", "Knee"
        ),
        PdfRow(
            "01/15/2021",
            "07:00 (ET)",
            "NYK@BOS",
            "Boston Celtics",
            "Pat Unknown",
            "Out",
            "Illness",
        ),
    ]
)
CLEAN = build_injury_pdf(
    rows=[
        PdfRow(
            "12/20/2026", "07:00 (ET)", "NYK@BOS", "Boston Celtics", "Jayson Tatum", "Out", "Rest"
        )
    ]
)
HEADERLESS = build_injury_pdf(
    rows=[
        PdfRow(
            "01/15/2021", "07:00 (ET)", "NYK@BOS", "Boston Celtics", "Jayson Tatum", "Out", "Knee"
        )
    ],
    header=False,
)
DECOY = build_injury_pdf(
    rows=[
        PdfRow(
            "01/01/1999", "01:00 (ET)", "NYK@BOS", "Boston Celtics", "Cached Ghost", "Out", "Cache"
        )
    ]
)


class _Clock:
    """Monotonic clock that moves only when the backfill asks to sleep."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps: list[float] = []
        self.requested: list[tuple[str, float]] = []

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds

    def transport(self, handler: Callable[[httpx.Request], httpx.Response]) -> httpx.MockTransport:
        def wrapped(request: httpx.Request) -> httpx.Response:
            self.requested.append((str(request.url), self.now))
            return handler(request)

        return httpx.MockTransport(wrapped)

    @property
    def urls(self) -> list[str]:
        return [url for url, _stamp in self.requested]


class _S3:
    """In-memory raw bucket. put_object bytes are what get_object returns."""

    def __init__(self) -> None:
        self.objects: dict[tuple[str, str], bytes] = {}

    def put_object(self, **kwargs: object) -> None:
        body = kwargs["Body"]
        if not isinstance(body, bytes):
            raise TypeError("body must be bytes")
        self.objects[(str(kwargs["Bucket"]), str(kwargs["Key"]))] = body

    def get_object(self, **kwargs: object) -> dict[str, object]:
        body = self.objects[(str(kwargs["Bucket"]), str(kwargs["Key"]))]

        class _Body:
            def read(self) -> bytes:
                return body

        return {"Body": _Body()}


class _CommitSpy:
    """Counts commit calls and leaves the test transaction open."""

    def __init__(self, conn: object) -> None:
        self._conn = conn
        self.commits = 0

    def execute(self, *args: object, **kwargs: object) -> object:
        return self._conn.execute(*args, **kwargs)  # type: ignore[attr-defined]

    def commit(self) -> None:
        self.commits += 1


def _paths(tmp_path: Path) -> tuple[Path, Path]:
    return tmp_path / "nested" / "report.json", tmp_path / "nested" / "checkpoint.json"


def _urls(tip: datetime) -> set[str]:
    return {
        injury_report_url(candidate_slots(tip - timedelta(hours=hours))[0]) for hours in LEAD_HOURS
    }


def _seed_roster(conn: object) -> None:
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO teams (team_id, abbreviation, full_name) VALUES
            (1, 'BOS', 'Boston Celtics'),
            (2, 'NYK', 'New York Knicks')
        """
    )
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO players (player_id, first_name, last_name, full_name, team_id)
        VALUES (10, 'Jayson', 'Tatum', 'Jayson Tatum', 1)
        """
    )


def _insert_game(conn: object, game_id: int, season: str, tip: datetime) -> None:
    conn.execute(  # type: ignore[attr-defined]
        """
        INSERT INTO games (
            game_id, season, season_type, tip_utc, status,
            home_team_id, away_team_id, available_at
        ) VALUES (%s, %s, 'regular', %s, 'Final', 1, 2, %s)
        """,
        (game_id, season, tip, tip),
    )


def _counts(conn: object) -> tuple[int, int]:
    reports = conn.execute("SELECT count(*) AS n FROM injury_reports").fetchone()["n"]  # type: ignore[attr-defined]
    rows = conn.execute("SELECT count(*) AS n FROM injury_report_rows").fetchone()["n"]  # type: ignore[attr-defined]
    dupes = conn.execute(  # type: ignore[attr-defined]
        """
        SELECT count(*) AS n FROM (
            SELECT 1
            FROM injury_report_rows
            GROUP BY report_id, team_id, player_raw
            HAVING count(*) > 1
        ) d
        """
    ).fetchone()["n"]
    assert dupes == 0
    distinct = conn.execute("SELECT count(DISTINCT url) AS n FROM injury_reports").fetchone()["n"]  # type: ignore[attr-defined]
    assert distinct == reports
    return int(reports), int(rows)


def _pdf(status: int, body: bytes) -> Callable[[httpx.Request], httpx.Response]:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, content=body)

    return handler


def _run(
    conn: object,
    clock: _Clock,
    handler: Callable[[httpx.Request], httpx.Response],
    report: Path,
    checkpoint: Path,
    *,
    s3: _S3 | None = None,
    min_interval: float = MIN_REQUEST_INTERVAL,
    seasons: list[str] | None = None,
    dry_run: bool = False,
    bucket: str = "raw-bucket",
    commit: bool = False,
    generated_at: datetime = GENERATED,
) -> dict[str, object]:
    return run_backfill(
        conn,
        report_path=report,
        checkpoint_path=checkpoint,
        bucket=bucket,
        s3_client=s3 if s3 is not None else _S3(),
        on=ON,
        seasons=seasons,
        dry_run=dry_run,
        min_interval=min_interval,
        transport=clock.transport(handler),
        sleep=clock.sleep,
        clock=clock.clock,
        generated_at=generated_at,
        commit=commit,
    )


def test_defaults_and_the_rate_floor_match_the_fetcher() -> None:
    """The report lives outside the tree, and the gap cannot be under one second."""
    assert DEFAULT_REPORT_PATH == Path("/workspace/reports/spo-186-injury-backfill-report.json")
    assert DEFAULT_CHECKPOINT_PATH == Path(
        "/workspace/reports/spo-186-injury-backfill-checkpoint.json"
    )
    assert MATCH_TARGET.numerator == 99
    assert MATCH_TARGET.denominator == 100
    assert MIN_REQUEST_INTERVAL == FETCH_MIN == 1.0
    assert "local_dir" not in inspect.signature(run_backfill).parameters
    assert "cache_dir" not in inspect.signature(run_backfill).parameters


def test_seasons_run_from_2020_21_through_the_current_season() -> None:
    """October 1 starts the new season. September 30 still belongs to the previous one."""
    assert seasons_through(date(2020, 9, 30)) == ()
    assert seasons_through(date(2020, 10, 1)) == ("2020-21",)
    assert seasons_through(date(2021, 6, 30)) == ("2020-21",)
    assert seasons_through(date(2021, 10, 1)) == ("2020-21", "2021-22")
    window = seasons_through(ON)
    assert window == (
        "2020-21",
        "2021-22",
        "2022-23",
        "2023-24",
        "2024-25",
        "2025-26",
        "2026-27",
    )


def test_as_of_date_uses_the_eastern_calendar() -> None:
    """03:30 UTC on October 1 is still September 30 in New York."""
    from ingest.injury_backfill import as_of_date

    assert as_of_date(datetime(2026, 10, 1, 3, 30, tzinfo=UTC)) == date(2026, 9, 30)
    assert as_of_date(datetime(2026, 10, 1, 4, 0, tzinfo=UTC)) == date(2026, 10, 1)
    assert seasons_through(date(2026, 9, 30))[-1] == "2025-26"
    assert seasons_through(date(2026, 10, 1))[-1] == "2026-27"


def test_snapshot_points_match_the_dispatcher_and_follow_tip() -> None:
    """Each stored game needs 12h, 6h, 3h, and 1h before tip. Other seasons are left out."""
    assert SNAPSHOT_POINTS == DISPATCH_POINTS
    assert POINT_HOURS == DISPATCH_HOURS
    tip = datetime(2021, 1, 16, 19, 7, tzinfo=ET)
    early = datetime(2021, 1, 10, tzinfo=UTC)
    games = (
        GameTip(2, "2020-21", early),
        GameTip(1, "2020-21", tip),
        GameTip(9, "2019-20", TIP_2019),
        GameTip(8, "2027-28", datetime(2027, 12, 1, tzinfo=UTC)),
        GameTip(3, "2020-21", early),
    )
    needs = snapshot_needs(games, on=ON)
    assert [item.season for item in needs] == ["2020-21"] * 12
    assert [(item.game_id, item.snapshot_point) for item in needs[:4]] == [
        (2, "12h"),
        (3, "12h"),
        (2, "6h"),
        (3, "6h"),
    ]
    own = [item for item in needs if item.game_id == 1]
    assert [item.snapshot_point for item in own] == ["12h", "6h", "3h", "1h"]
    for item in own:
        assert item.target_utc == target_at(item.snapshot_point, tip)
        assert item.target_utc.utcoffset() == timedelta(0)
    with pytest.raises(ValueError, match="timezone-aware"):
        snapshot_needs((GameTip(1, "2020-21", datetime(2021, 1, 16)),), on=ON)
    with pytest.raises(ValueError, match="season"):
        snapshot_needs(games, on=ON, seasons=("2019-20",))
    only = snapshot_needs(games, on=ON, seasons=("2020-21",))
    assert {item.game_id for item in only} == {1, 2, 3}


def test_match_rate_target_is_99_percent() -> None:
    """99/100 meets the target. 989/1000 and an empty season do not."""
    window = ("2020-21", "2021-22", "2022-23", "2023-24", "2024-25")
    when = datetime(2021, 1, 15, tzinfo=UTC)

    def record(season: str, report_id: int, matched: int, parsed: int) -> CheckpointRecord:
        return CheckpointRecord(
            game_id=report_id,
            season=season,
            snapshot_point="12h",
            target_utc=when,
            outcome="fetched",
            report_id=report_id,
            url=f"https://example.test/{report_id}.pdf",
            parsed_rows=parsed,
            matched_players=matched,
            unmatched_players=parsed - matched,
            unmatched_names=() if matched == parsed else ("Zed Missing",),
        )

    needs = tuple(
        SnapshotNeed(report_id, season, "12h", when)
        for report_id, season in ((1, "2020-21"), (2, "2021-22"), (3, "2022-23"), (4, "2023-24"))
    )
    report = build_backfill_report(
        needs=needs,
        completed=(
            record("2020-21", 1, 99, 100),
            record("2021-22", 2, 98, 100),
            record("2022-23", 3, 989, 1000),
            record("2023-24", 4, 990, 1000),
        ),
        errors=(),
        season_window=window,
        dry_run=False,
        generated_at=GENERATED,
        min_interval=1.0,
    )
    by_season = {row["season"]: row for row in report["seasons"]}
    assert by_season["2020-21"]["match_rate"] == "99/100"
    assert by_season["2020-21"]["meets_match_target"] is True
    assert by_season["2021-22"]["match_rate"] == "98/100"
    assert by_season["2021-22"]["meets_match_target"] is False
    assert by_season["2022-23"]["meets_match_target"] is False
    assert by_season["2023-24"]["meets_match_target"] is True
    assert by_season["2024-25"]["parsed_rows"] == 0
    assert by_season["2024-25"]["match_rate"] is None
    assert by_season["2024-25"]["meets_match_target"] is False
    assert report["match_target"] == "99/100"


def test_report_counts_shared_pdfs_once_and_ranks_unmatched_names() -> None:
    """Two games that resolved to one PDF count those player rows once."""
    when = datetime(2021, 1, 15, 12, tzinfo=UTC)
    names = tuple(f"P{index:02d}" for index in range(25))
    shared = CheckpointRecord(
        game_id=1,
        season="2020-21",
        snapshot_point="12h",
        target_utc=when,
        outcome="fetched",
        report_id=5,
        url="https://example.test/shared.pdf",
        parsed_rows=10,
        matched_players=8,
        unmatched_players=2,
        unmatched_names=("Alpha", "Beta"),
    )
    again = CheckpointRecord(
        game_id=2,
        season="2020-21",
        snapshot_point="12h",
        target_utc=when,
        outcome="fetched",
        report_id=5,
        url="https://example.test/shared.pdf",
        parsed_rows=10,
        matched_players=8,
        unmatched_players=2,
        unmatched_names=("Alpha", "Beta"),
    )
    other = CheckpointRecord(
        game_id=1,
        season="2020-21",
        snapshot_point="6h",
        target_utc=when + timedelta(hours=6),
        outcome="fetched",
        report_id=6,
        url="https://example.test/other.pdf",
        parsed_rows=len(names),
        matched_players=0,
        unmatched_players=len(names),
        unmatched_names=names,
    )
    missing = CheckpointRecord(
        game_id=1,
        season="2020-21",
        snapshot_point="3h",
        target_utc=when + timedelta(hours=9),
        outcome="missing",
        report_id=None,
        url=None,
        parsed_rows=0,
        matched_players=0,
        unmatched_players=0,
        unmatched_names=(),
    )
    needs = (
        SnapshotNeed(1, "2020-21", "12h", when),
        SnapshotNeed(2, "2020-21", "12h", when),
        SnapshotNeed(1, "2020-21", "6h", other.target_utc),
        SnapshotNeed(1, "2020-21", "3h", missing.target_utc),
        SnapshotNeed(1, "2020-21", "1h", when + timedelta(hours=11)),
    )
    error = BackfillError(
        game_id=1,
        season="2020-21",
        snapshot_point="1h",
        target_utc=needs[4].target_utc,
        kind="http",
        detail="HTTP 500",
    )
    report = build_backfill_report(
        needs=needs,
        completed=(shared, again, other, missing),
        errors=(error,),
        season_window=("2020-21",),
        dry_run=False,
        generated_at=GENERATED,
        min_interval=1.0,
    )
    season = report["seasons"][0]
    assert season["snapshot_points_needed"] == 5
    assert season["snapshot_points_fetched"] == 3
    assert season["snapshot_points_missing"] == 1
    assert season["snapshot_points_failed"] == 1
    assert season["snapshot_points_completed"] == 4
    assert season["unique_pdfs_fetched"] == 2
    assert season["parsed_rows"] == 35
    assert season["matched_players"] == 8
    assert season["unmatched_players"] == 27
    ranked = season["top_unmatched_players"]
    assert ranked[0] == {"name": "Alpha", "count": 1}
    assert [item["name"] for item in ranked].count("Alpha") == 1
    assert len(ranked) == 20
    assert [item["name"] for item in ranked if item["name"].startswith("P")] == [
        f"P{index:02d}" for index in range(18)
    ]
    assert report["errors"] == [
        {
            "game_id": 1,
            "season": "2020-21",
            "snapshot_point": "1h",
            "target_utc": needs[4].target_utc.astimezone(UTC).isoformat(),
            "kind": "http",
            "detail": "HTTP 500",
        }
    ]


def test_interval_below_one_second_is_rejected(tmp_path: Path) -> None:
    """A non-finite or sub-second gap raises before any request."""
    report, checkpoint = _paths(tmp_path)
    clock = _Clock()

    def handler(_request: httpx.Request) -> httpx.Response:
        raise AssertionError("requested")

    for bad in (0.5, 0.0, float("nan"), float("inf"), float("-inf")):
        with pytest.raises(ValueError, match="finite"):
            _run(object(), clock, handler, report, checkpoint, min_interval=bad)
    assert clock.requested == []
    assert not report.exists()


def test_report_and_checkpoint_inside_the_repository_are_refused(tmp_path: Path) -> None:
    """Neither file is created when either path is inside the checkout."""
    clock = _Clock()

    def handler(_request: httpx.Request) -> httpx.Response:
        raise AssertionError("requested")

    repo_report = REPO_ROOT / "spo-186-should-not-exist.json"
    outside = tmp_path / "outside.json"
    try:
        with pytest.raises(ValueError, match="git"):
            _run(object(), clock, handler, repo_report, outside)
        with pytest.raises(ValueError, match="git"):
            _run(object(), clock, handler, outside, REPO_ROOT / "spo-186-checkpoint.json")
        assert clock.requested == []
        assert not repo_report.exists()
        assert not outside.exists()
    finally:
        repo_report.unlink(missing_ok=True)


def test_bucket_unknown_season_and_corrupt_checkpoint_are_rejected(tmp_path: Path) -> None:
    """Configuration errors stop the run before a request."""
    report, checkpoint = _paths(tmp_path)
    clock = _Clock()

    def handler(_request: httpx.Request) -> httpx.Response:
        raise AssertionError("requested")

    with pytest.raises(ValueError, match="bucket"):
        _run(object(), clock, handler, report, checkpoint, bucket="")
    with pytest.raises(ValueError, match="season"):
        _run(object(), clock, handler, report, checkpoint, seasons=["2019-20"], dry_run=True)
    checkpoint.parent.mkdir(parents=True, exist_ok=True)
    checkpoint.write_text("{", encoding="utf-8")
    with pytest.raises(ValueError, match="checkpoint"):
        _run(object(), clock, handler, report, checkpoint, dry_run=True)
    checkpoint.write_text('{"version": 2, "completed": []}', encoding="utf-8")
    with pytest.raises(ValueError, match="checkpoint"):
        _run(object(), clock, handler, report, checkpoint, dry_run=True)
    assert clock.requested == []


def test_backfill_fetches_parses_and_spaces_requests(conn: object, tmp_path: Path) -> None:
    """SPO-179 archives the HTTP body and SPO-184 matches it. A local PDF is not the cache."""
    _seed_roster(conn)
    _insert_game(conn, 1, "2020-21", TIP_2021)
    _insert_game(conn, 2, "2020-21", TIP_2021)
    _insert_game(conn, 3, "2026-27", TIP_2026)
    _insert_game(conn, 4, "2019-20", TIP_2019)
    decoy = tmp_path / "cached.pdf"
    decoy.write_bytes(DECOY)
    rich_urls = _urls(TIP_2021)
    clean_urls = _urls(TIP_2026)
    legacy = _urls(TIP_2019)
    report_path, checkpoint_path = _paths(tmp_path)
    clock = _Clock()
    spy = _CommitSpy(conn)

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        assert url not in legacy
        if url in rich_urls:
            return httpx.Response(200, content=RICH)
        if url in clean_urls:
            return httpx.Response(200, content=CLEAN)
        return httpx.Response(404)

    report = _run(spy, clock, handler, report_path, checkpoint_path, commit=True)
    assert clock.urls and set(clock.urls) == rich_urls | clean_urls
    assert len(clock.urls) == 8
    assert clock.sleeps == [1.0] * 7
    times = [stamp for _url, stamp in clock.requested]
    assert all(later - earlier == 1.0 for earlier, later in zip(times, times[1:], strict=False))
    assert spy.commits == 8
    assert _counts(conn) == (8, 12)
    stored_sha = {
        row["sha256"]
        for row in conn.execute("SELECT sha256 FROM injury_reports").fetchall()  # type: ignore[attr-defined]
    }
    assert hashlib.sha256(DECOY).hexdigest() not in stored_sha
    assert hashlib.sha256(RICH).hexdigest() in stored_sha
    names = {
        row["player_raw"]
        for row in conn.execute("SELECT player_raw FROM injury_report_rows").fetchall()  # type: ignore[attr-defined]
    }
    assert names == {"Jayson Tatum", "Pat Unknown"}
    tatum = conn.execute(  # type: ignore[attr-defined]
        """
        SELECT player_id, match_method FROM injury_report_rows
        WHERE player_raw = 'Jayson Tatum' LIMIT 1
        """
    ).fetchone()
    unknown = conn.execute(  # type: ignore[attr-defined]
        """
        SELECT player_id, match_method FROM injury_report_rows
        WHERE player_raw = 'Pat Unknown' LIMIT 1
        """
    ).fetchone()
    assert tatum["player_id"] == 10
    assert tatum["match_method"] == "exact"
    assert unknown["player_id"] is None
    assert unknown["match_method"] == "unmatched"
    assert not path_inside_repository(report_path)
    assert json.loads(report_path.read_text(encoding="utf-8")) == report
    assert report["task"] == "SPO-186"
    assert report["dry_run"] is False
    assert report["generated_at"] == GENERATED.isoformat()
    assert report["min_interval_seconds"] == 1.0
    by_season = {row["season"]: row for row in report["seasons"]}  # type: ignore[attr-defined]
    assert list(by_season) == list(seasons_through(ON))
    early = by_season["2020-21"]
    assert early["snapshot_points_needed"] == 8
    assert early["snapshot_points_fetched"] == 8
    assert early["snapshot_points_missing"] == 0
    assert early["snapshot_points_failed"] == 0
    assert early["unique_pdfs_fetched"] == 4
    assert early["parsed_rows"] == 8
    assert early["matched_players"] == 4
    assert early["unmatched_players"] == 4
    assert early["match_rate"] == "4/8"
    assert early["meets_match_target"] is False
    assert early["top_unmatched_players"] == [{"name": "Pat Unknown", "count": 4}]
    current = by_season["2026-27"]
    assert current["snapshot_points_needed"] == 4
    assert current["unique_pdfs_fetched"] == 4
    assert current["parsed_rows"] == 4
    assert current["matched_players"] == 4
    assert current["unmatched_players"] == 0
    assert current["match_rate"] == "4/4"
    assert current["meets_match_target"] is True
    assert current["top_unmatched_players"] == []
    assert by_season["2024-25"]["snapshot_points_needed"] == 0
    assert by_season["2024-25"]["match_rate"] is None
    assert report["errors"] == []
    completed = json.loads(checkpoint_path.read_text(encoding="utf-8"))
    assert completed["version"] == 1
    assert len(completed["completed"]) == 12
    assert {item["game_id"] for item in completed["completed"]} == {1, 2, 3}


def test_reruns_skip_or_upsert_without_duplicate_rows(conn: object, tmp_path: Path) -> None:
    """A ready stored PDF is not fetched again. Deleting the row upserts once."""
    _seed_roster(conn)
    _insert_game(conn, 1, "2020-21", TIP_2021)
    report_path, checkpoint_path = _paths(tmp_path)
    urls = _urls(TIP_2021)
    first = _Clock()
    payload = _run(
        conn,
        first,
        _pdf(200, RICH),
        report_path,
        checkpoint_path,
        min_interval=2.0,
    )
    assert first.sleeps == [2.0, 2.0, 2.0]
    assert _counts(conn) == (4, 8)
    assert payload["seasons"][0]["match_rate"] == "4/8"  # type: ignore[index]

    second = _Clock()

    def boom(_request: httpx.Request) -> httpx.Response:
        raise AssertionError("completed point was requested again")

    dry = _run(
        conn,
        second,
        boom,
        report_path,
        checkpoint_path,
        min_interval=2.0,
        dry_run=True,
    )
    assert second.requested == []
    assert dry["dry_run"] is True
    assert dry["seasons"][0]["snapshot_points_fetched"] == 4  # type: ignore[index]
    assert _counts(conn) == (4, 8)

    third = _Clock()
    again = _run(conn, third, boom, report_path, checkpoint_path, min_interval=2.0)
    assert third.requested == []
    assert again["errors"] == []
    assert _counts(conn) == (4, 8)

    checkpoint_path.unlink()
    fourth = _Clock()
    kept = _run(conn, fourth, boom, report_path, checkpoint_path, min_interval=2.0)
    assert fourth.requested == []
    assert kept["errors"] == []
    assert _counts(conn) == (4, 8)

    conn.execute("DELETE FROM injury_report_rows")  # type: ignore[attr-defined]
    conn.execute("DELETE FROM injury_reports")  # type: ignore[attr-defined]
    checkpoint_path.unlink()
    fifth = _Clock()
    _run(conn, fifth, _pdf(200, RICH), report_path, checkpoint_path, min_interval=2.0)
    assert set(fifth.urls) == urls
    assert len(fifth.urls) == 4
    assert _counts(conn) == (4, 8)


def test_stale_fetched_checkpoint_without_a_row_is_redone(conn: object, tmp_path: Path) -> None:
    """A checkpoint that names a missing report is not treated as done."""
    _seed_roster(conn)
    _insert_game(conn, 1, "2020-21", TIP_2021)
    report_path, checkpoint_path = _paths(tmp_path)
    checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
    checkpoint_path.write_text(
        json.dumps(
            {
                "version": 1,
                "completed": [
                    {
                        "game_id": 1,
                        "season": "2020-21",
                        "snapshot_point": "12h",
                        "target_utc": "2021-01-15T12:00:00+00:00",
                        "outcome": "fetched",
                        "report_id": 999999,
                        "url": "https://example.test/missing.pdf",
                        "parsed_rows": 50,
                        "matched_players": 50,
                        "unmatched_players": 0,
                        "unmatched_names": [],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    clock = _Clock()
    report = _run(conn, clock, _pdf(200, RICH), report_path, checkpoint_path)
    assert len(clock.urls) == 4
    season = report["seasons"][0]  # type: ignore[index]
    assert season["parsed_rows"] == 8
    assert season["matched_players"] == 4
    assert _counts(conn) == (4, 8)
    saved = json.loads(checkpoint_path.read_text(encoding="utf-8"))
    assert {item["report_id"] for item in saved["completed"]} != {999999}


def test_missing_pdf_is_checkpointed_and_skipped_on_rerun(conn: object, tmp_path: Path) -> None:
    """Every unpublished slot is recorded, and the next run does not request it again."""
    _seed_roster(conn)
    _insert_game(conn, 1, "2020-21", TIP_2021)
    report_path, checkpoint_path = _paths(tmp_path)
    clock = _Clock()
    report = _run(conn, clock, _pdf(404, b""), report_path, checkpoint_path)
    season = report["seasons"][0]  # type: ignore[index]
    assert season["snapshot_points_needed"] == 4
    assert season["snapshot_points_missing"] == 4
    assert season["snapshot_points_fetched"] == 0
    assert season["snapshot_points_failed"] == 0
    assert season["parsed_rows"] == 0
    assert report["errors"] == []
    assert _counts(conn) == (0, 0)
    assert clock.requested
    saved = json.loads(checkpoint_path.read_text(encoding="utf-8"))
    assert {item["outcome"] for item in saved["completed"]} == {"missing"}

    again = _Clock()

    def boom(_request: httpx.Request) -> httpx.Response:
        raise AssertionError("missing point was requested again")

    second = _run(conn, again, boom, report_path, checkpoint_path)
    assert again.requested == []
    assert second["seasons"][0]["snapshot_points_missing"] == 4  # type: ignore[index]
    assert _counts(conn) == (0, 0)


def test_handwritten_missing_checkpoint_skips_without_a_database_row(
    conn: object, tmp_path: Path
) -> None:
    """A missing outcome has no injury_reports row and is still complete."""
    _seed_roster(conn)
    _insert_game(conn, 1, "2020-21", TIP_2021)
    report_path, checkpoint_path = _paths(tmp_path)
    checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
    checkpoint_path.write_text(
        json.dumps(
            {
                "version": 1,
                "completed": [
                    {
                        "game_id": 1,
                        "season": "2020-21",
                        "snapshot_point": point,
                        "target_utc": "2021-01-15T12:00:00+00:00",
                        "outcome": "missing",
                        "report_id": None,
                        "url": None,
                        "parsed_rows": 0,
                        "matched_players": 0,
                        "unmatched_players": 0,
                        "unmatched_names": [],
                    }
                    for point in ("12h", "6h", "3h", "1h")
                ],
            }
        ),
        encoding="utf-8",
    )
    clock = _Clock()

    def boom(_request: httpx.Request) -> httpx.Response:
        raise AssertionError("checkpointed miss was requested")

    report = _run(conn, clock, boom, report_path, checkpoint_path)
    assert clock.requested == []
    assert report["seasons"][0]["snapshot_points_missing"] == 4  # type: ignore[index]
    assert _counts(conn) == (0, 0)


def test_http_and_network_errors_do_not_abort(conn: object, tmp_path: Path) -> None:
    """A 500 and a dropped connection are recorded. Later games still run, and no row is stored."""
    _seed_roster(conn)
    _insert_game(conn, 1, "2020-21", TIP_2021)
    _insert_game(conn, 2, "2020-21", TIP_FEB)
    report_path, checkpoint_path = _paths(tmp_path)
    failed = _urls(TIP_2021)
    denied = _urls(TIP_FEB)
    clock = _Clock()

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url in failed:
            raise httpx.ConnectError("reset")
        if url in denied:
            return httpx.Response(500)
        return httpx.Response(404)

    report = _run(conn, clock, handler, report_path, checkpoint_path)
    errors = report["errors"]
    assert isinstance(errors, list)
    assert len(errors) == 8
    assert {item["kind"] for item in errors} == {"fetch", "http"}
    assert {item["detail"] for item in errors} == {"network error", "HTTP 500"}
    assert _counts(conn) == (0, 0)
    saved = json.loads(checkpoint_path.read_text(encoding="utf-8"))
    assert saved["completed"] == []
    assert report["seasons"][0]["snapshot_points_failed"] == 8  # type: ignore[index]


def test_parse_failure_is_recorded_and_a_later_run_can_recover(
    conn: object, tmp_path: Path
) -> None:
    """A headerless PDF does not stop the run. The next run upserts the same URLs."""
    _seed_roster(conn)
    _insert_game(conn, 1, "2020-21", TIP_2021)
    report_path, checkpoint_path = _paths(tmp_path)
    first_clock = _Clock()
    first = _run(conn, first_clock, _pdf(200, HEADERLESS), report_path, checkpoint_path)
    assert len(first["errors"]) == 4  # type: ignore[arg-type]
    assert {item["kind"] for item in first["errors"]} == {"parse"}  # type: ignore[attr-defined]
    assert _counts(conn) == (4, 0)
    status = {
        row["parse_status"]
        for row in conn.execute("SELECT parse_status FROM injury_reports").fetchall()  # type: ignore[attr-defined]
    }
    assert status == {"failed"}
    saved = json.loads(checkpoint_path.read_text(encoding="utf-8"))
    assert saved["completed"] == []

    second_clock = _Clock()
    second = _run(conn, second_clock, _pdf(200, RICH), report_path, checkpoint_path)
    assert second["errors"] == []
    assert len(second_clock.urls) == 4
    assert _counts(conn) == (4, 8)
    status = {
        row["parse_status"]
        for row in conn.execute("SELECT parse_status FROM injury_reports").fetchall()  # type: ignore[attr-defined]
    }
    assert status == {"ok"}
    sha = {
        row["sha256"]
        for row in conn.execute("SELECT sha256 FROM injury_reports").fetchall()  # type: ignore[attr-defined]
    }
    assert sha == {hashlib.sha256(RICH).hexdigest()}


def test_resume_after_partial_failure_fetches_only_the_rest(conn: object, tmp_path: Path) -> None:
    """Points that already parsed are not requested after a later game failed."""
    _seed_roster(conn)
    _insert_game(conn, 1, "2020-21", TIP_2021)
    _insert_game(conn, 2, "2020-21", TIP_FEB)
    report_path, checkpoint_path = _paths(tmp_path)
    done = _urls(TIP_2021)
    pending = _urls(TIP_FEB)

    def first_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url in done:
            return httpx.Response(200, content=RICH)
        if url in pending:
            return httpx.Response(500)
        return httpx.Response(404)

    first_clock = _Clock()
    first = _run(conn, first_clock, first_handler, report_path, checkpoint_path)
    assert len(first["errors"]) == 4  # type: ignore[arg-type]
    assert _counts(conn) == (4, 8)
    saved = json.loads(checkpoint_path.read_text(encoding="utf-8"))
    assert {item["game_id"] for item in saved["completed"]} == {1}

    def second_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        assert url not in done
        if url in pending:
            return httpx.Response(200, content=CLEAN)
        return httpx.Response(404)

    second_clock = _Clock()
    second = _run(conn, second_clock, second_handler, report_path, checkpoint_path)
    assert set(second_clock.urls) == pending
    assert second["errors"] == []
    assert _counts(conn) == (8, 12)
    season = second["seasons"][0]  # type: ignore[index]
    assert season["snapshot_points_fetched"] == 8
    assert season["snapshot_points_failed"] == 0
    assert season["parsed_rows"] == 12
    assert season["matched_players"] == 8
    assert season["unmatched_players"] == 4


def test_cli_help_dry_run_and_bad_arguments(
    conn: object, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Help and a dry run write no PDF. A repo path and a missing bucket exit 2."""
    assert main(["injury-backfill", "--help"]) == 0
    help_text = "".join(capsys.readouterr().out.split())
    assert "dry-run" in help_text
    assert "spo-186-injury-backfill-report.json" in help_text

    _seed_roster(conn)
    _insert_game(conn, 1, "2020-21", TIP_2021)
    report_path, checkpoint_path = _paths(tmp_path)
    clock = _Clock()

    def boom(_request: httpx.Request) -> httpx.Response:
        raise AssertionError("dry run requested a PDF")

    code = main(
        [
            "injury-backfill",
            "--dry-run",
            "--on",
            "2026-12-12",
            "--report",
            str(report_path),
            "--checkpoint",
            str(checkpoint_path),
            "--s3-bucket",
            "raw-bucket",
        ],
        connect=lambda: conn,
        commit=False,
        transport=clock.transport(boom),
        sleep=clock.sleep,
        monotonic=clock.clock,
        now=GENERATED,
    )
    assert code == 0
    assert clock.requested == []
    assert not checkpoint_path.exists()
    payload = json.loads(report_path.read_text(encoding="utf-8"))
    assert payload["dry_run"] is True
    assert payload["task"] == "SPO-186"
    by_season = {row["season"]: row for row in payload["seasons"]}
    assert by_season["2020-21"]["snapshot_points_needed"] == 4
    assert by_season["2020-21"]["snapshot_points_fetched"] == 0
    assert by_season["2026-27"]["snapshot_points_needed"] == 0
    assert not path_inside_repository(report_path)

    missing_bucket = main(
        ["injury-backfill", "--report", str(report_path), "--checkpoint", str(checkpoint_path)],
        connect=lambda: conn,
        commit=False,
    )
    assert missing_bucket == 2
    assert "bucket" in capsys.readouterr().err

    bad_on = main(
        [
            "injury-backfill",
            "--dry-run",
            "--on",
            "not-a-date",
            "--report",
            str(report_path),
            "--checkpoint",
            str(checkpoint_path),
        ],
        connect=lambda: conn,
        commit=False,
    )
    assert bad_on == 2

    repo_report = REPO_ROOT / "spo-186-should-not-exist.json"
    try:
        refused = main(
            [
                "injury-backfill",
                "--dry-run",
                "--on",
                "2026-12-12",
                "--report",
                str(repo_report),
                "--checkpoint",
                str(checkpoint_path),
            ],
            connect=lambda: conn,
            commit=False,
        )
        assert refused == 2
        assert not repo_report.exists()
    finally:
        repo_report.unlink(missing_ok=True)
