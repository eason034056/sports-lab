"""Backfill official NBA injury PDFs for each game snapshot from 2020-21 on.

SPO-179 fetches the PDF that was current at a timestamp. SPO-184 reads those
bytes back and matches player names. This module asks for the report in
effect at each game's 12h, 6h, 3h, and 1h snapshot. The bytes always come
from that fetch. A file already on disk is not opened.

Each official URL is requested at most once per run. A snapshot walks
``candidate_slots`` from newest to oldest. A 403 or 404 is remembered, so
a later snapshot does not probe that file again. A URL already parsed in
this run, or already stored in ``injury_reports`` with ``parse_status``
``ok`` or ``empty_valid`` and public at the snapshot, is reused with no
second fetch and no change to ``published_at_et``. That includes a resume, when the
in-memory map starts empty and the earlier snapshot is already in the
checkpoint. Snapshots run oldest target first, so the stored publication time stays on the earlier
slot when the fall-back hour repeats an Eastern clock time. Postgres upserts
``injury_reports`` on ``url`` and replaces ``injury_report_rows`` for that
report, so a second run does not insert a duplicate. A checkpoint outside
the checkout records points that finished (a PDF was parsed, or the
24-hour window was unpublished). Points that failed with a network error,
an HTTP error, a database error, or a bad PDF are left out of the
checkpoint and tried again next time. A database error rolls back only
that snapshot's savepoint, so the connection can continue.

The coverage report is JSON, also outside the checkout. Its default path
is ``/workspace/reports/spo-186-injury-backfill-report.json``.
"""

from __future__ import annotations

import json
import math
import os
import tempfile
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from fractions import Fraction
from pathlib import Path
from typing import Any

import httpx
import psycopg

from ingest.injury_parse import (
    InjuryParseError,
    injury_unmatched_metrics,
    parse_archived_injury_report,
)
from ingest.injury_reports import (
    ET,
    MIN_REQUEST_INTERVAL,
    InjuryReportClient,
    InjuryReportError,
    InjuryReportHttpError,
    candidate_slots,
    fetch_injury_report,
    injury_report_url,
    latest_public,
    public_from,
)
from ingest.schedule import path_inside_repository, season_label

FIRST_SEASON_START = 2020
SNAPSHOT_POINTS: tuple[str, ...] = ("12h", "6h", "3h", "1h")
POINT_HOURS: dict[str, int] = {"12h": 12, "6h": 6, "3h": 3, "1h": 1}
MATCH_TARGET = Fraction(99, 100)
TOP_UNMATCHED = 20
# 1: a point could use a report before it was public
CHECKPOINT_VERSION = 2
DEFAULT_REPORT_PATH = Path("/workspace/reports/spo-186-injury-backfill-report.json")
DEFAULT_CHECKPOINT_PATH = Path("/workspace/reports/spo-186-injury-backfill-checkpoint.json")
_READY = frozenset({"ok", "empty_valid"})


class _CheckpointError(ValueError):
    """The checkpoint file cannot be used to resume."""


@dataclass(frozen=True)
class GameTip:
    """One game the backfill may need injury reports for."""

    game_id: int
    season: str
    tip_utc: datetime


@dataclass(frozen=True)
class SnapshotNeed:
    """One snapshot of one game.

    ``target_utc`` is the instant the snapshot opens: tip minus 12, 6, 3,
    or 1 hour. It is the same instant ``dispatcher.points.target_at`` returns.
    """

    game_id: int
    season: str
    snapshot_point: str
    target_utc: datetime


@dataclass(frozen=True)
class CheckpointRecord:
    """A snapshot point that does not need another HTTP call.

    ``outcome`` is ``fetched`` when a PDF was parsed, or ``missing`` when
    every slot in the 24-hour window was unpublished. ``parsed_rows`` and
    the player counts describe that PDF. A shared PDF repeats them on each
    game; the report counts the PDF once.
    """

    game_id: int
    season: str
    snapshot_point: str
    target_utc: datetime
    outcome: str
    report_id: int | None
    url: str | None
    parsed_rows: int
    matched_players: int
    unmatched_players: int
    unmatched_names: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        """JSON object for one completed point."""
        return {
            "game_id": self.game_id,
            "season": self.season,
            "snapshot_point": self.snapshot_point,
            "target_utc": self.target_utc.astimezone(UTC).isoformat(),
            "outcome": self.outcome,
            "report_id": self.report_id,
            "url": self.url,
            "parsed_rows": self.parsed_rows,
            "matched_players": self.matched_players,
            "unmatched_players": self.unmatched_players,
            "unmatched_names": list(self.unmatched_names),
        }

    @classmethod
    def from_dict(cls, item: Mapping[str, Any]) -> CheckpointRecord:
        """Build a record from one checkpoint object."""
        outcome = item["outcome"]
        if outcome not in {"fetched", "missing"}:
            raise ValueError("checkpoint outcome is invalid")
        point = item["snapshot_point"]
        if point not in POINT_HOURS:
            raise ValueError("checkpoint snapshot point is invalid")
        report_raw = item["report_id"]
        report_id = None if report_raw is None else int(report_raw)
        url_raw = item["url"]
        url = None if url_raw is None else str(url_raw)
        names = item["unmatched_names"]
        if not isinstance(names, list) or not all(isinstance(name, str) for name in names):
            raise ValueError("checkpoint names are invalid")
        target = datetime.fromisoformat(str(item["target_utc"]))
        if target.tzinfo is None or target.utcoffset() is None:
            raise ValueError("checkpoint target must be timezone-aware")
        return cls(
            game_id=int(item["game_id"]),
            season=str(item["season"]),
            snapshot_point=str(point),
            target_utc=target.astimezone(UTC),
            outcome=str(outcome),
            report_id=report_id,
            url=url,
            parsed_rows=int(item["parsed_rows"]),
            matched_players=int(item["matched_players"]),
            unmatched_players=int(item["unmatched_players"]),
            unmatched_names=tuple(names),
        )


@dataclass(frozen=True)
class BackfillError:
    """One snapshot point that was not checkpointed."""

    game_id: int
    season: str
    snapshot_point: str
    target_utc: datetime
    kind: str
    detail: str


@dataclass
class _Attempt:
    """The result of fetching one slot, shared by every game that needs it."""

    status: str
    mutated: bool
    fetch_report_id: int | None = None
    fetch_url: str | None = None
    parsed_rows: int = 0
    matched_players: int = 0
    unmatched_players: int = 0
    unmatched_names: tuple[str, ...] = ()
    error_kind: str | None = None
    error_detail: str | None = None


def current_season_start(on: date) -> int:
    """Return the October year of the NBA season that contains ``on``.

    October 1 starts the new season. A date in September still belongs to
    the season that started the previous October.
    """
    if on.month >= 10:
        return on.year
    return on.year - 1


def seasons_through(on: date) -> tuple[str, ...]:
    """Return ``2020-21`` through the season that contains ``on``.

    The tuple is empty when ``on`` is before the 2020-21 season.
    """
    end = current_season_start(on)
    if end < FIRST_SEASON_START:
        return ()
    return tuple(season_label(year) for year in range(FIRST_SEASON_START, end + 1))


def as_of_date(now: datetime | None = None) -> date:
    """Return the Eastern calendar date used to choose the current season."""
    current = datetime.now(UTC) if now is None else now
    if current.tzinfo is None or current.utcoffset() is None:
        raise ValueError("timestamp must be timezone-aware")
    return current.astimezone(ET).date()


def resolve_seasons(on: date, seasons: Sequence[str] | None) -> tuple[str, ...]:
    """Keep ``seasons`` that sit inside the 2020-21 through current window.

    ``None`` means the whole window. A label outside the window raises.
    The result follows the window order, oldest first.
    """
    window = seasons_through(on)
    if seasons is None:
        return window
    allowed = set(window)
    unknown = [item for item in seasons if item not in allowed]
    if unknown:
        joined = ", ".join(unknown)
        raise ValueError(f"season is outside 2020-21 through the current season: {joined}")
    chosen = set(seasons)
    return tuple(item for item in window if item in chosen)


def _as_utc(instant: datetime) -> datetime:
    """Return ``instant`` as UTC. A naive value is rejected."""
    if instant.tzinfo is None or instant.utcoffset() is None:
        raise ValueError("tip_utc must be timezone-aware")
    return instant.astimezone(UTC)


def snapshot_needs(
    games: Sequence[GameTip],
    *,
    on: date,
    seasons: Sequence[str] | None = None,
) -> tuple[SnapshotNeed, ...]:
    """List the snapshot instants each game needs.

    Games whose season is outside ``2020-21`` through the season of ``on``
    are omitted. Within one target instant, the lower ``game_id`` comes
    first. The four points of one game come out oldest first because 12h
    before tip is earlier than 1h before tip.
    """
    allowed = set(resolve_seasons(on, seasons))
    chosen: list[SnapshotNeed] = []
    for game in games:
        if game.season not in allowed:
            continue
        tip = _as_utc(game.tip_utc)
        for point in SNAPSHOT_POINTS:
            chosen.append(
                SnapshotNeed(
                    game_id=game.game_id,
                    season=game.season,
                    snapshot_point=point,
                    target_utc=tip - timedelta(hours=POINT_HOURS[point]),
                )
            )
    chosen.sort(
        key=lambda item: (
            item.target_utc,
            item.game_id,
            SNAPSHOT_POINTS.index(item.snapshot_point),
        )
    )
    return tuple(chosen)


def meets_match_target(matched: int, parsed: int) -> bool:
    """True when ``matched / parsed`` is at least 99 percent.

    An empty season is not a pass. There is nothing to sign off.
    """
    if parsed <= 0 or matched < 0 or matched > parsed:
        return False
    return Fraction(matched, parsed) >= MATCH_TARGET


def _point_key(game_id: int, snapshot_point: str) -> str:
    return f"{game_id}:{snapshot_point}"


def _error_sort(error: BackfillError) -> tuple[datetime, int, int]:
    return (error.target_utc, error.game_id, SNAPSHOT_POINTS.index(error.snapshot_point))


def _error_dict(error: BackfillError) -> dict[str, object]:
    return {
        "game_id": error.game_id,
        "season": error.season,
        "snapshot_point": error.snapshot_point,
        "target_utc": error.target_utc.astimezone(UTC).isoformat(),
        "kind": error.kind,
        "detail": error.detail,
    }


def build_backfill_report(
    *,
    needs: Sequence[SnapshotNeed],
    completed: Sequence[CheckpointRecord],
    errors: Sequence[BackfillError],
    season_window: Sequence[str],
    dry_run: bool,
    generated_at: datetime,
    min_interval: float,
) -> dict[str, Any]:
    """Summarize one run by season.

    Player rows are counted once per ``report_id`` inside a season, even
    when several games resolved to that PDF. Snapshot points are counted
    once per game. ``match_rate`` is ``matched/parsed`` with those counts
    unreduced, or null when the season parsed no rows. ``meets_match_target``
    is true only when that ratio is at least 99/100.
    """
    need_keys = {(item.game_id, item.snapshot_point) for item in needs}
    relevant = [item for item in completed if (item.game_id, item.snapshot_point) in need_keys]
    done = {(item.game_id, item.snapshot_point) for item in relevant}
    visible_errors = [
        item
        for item in errors
        if (item.game_id, item.snapshot_point) in need_keys
        and (item.game_id, item.snapshot_point) not in done
    ]
    seasons: list[dict[str, Any]] = []
    for season in season_window:
        season_needs = [item for item in needs if item.season == season]
        records = [item for item in relevant if item.season == season]
        season_errors = [item for item in visible_errors if item.season == season]
        seen: set[int] = set()
        parsed = 0
        matched = 0
        unmatched = 0
        urls: set[str] = set()
        name_counts: dict[str, int] = {}
        for record in records:
            if record.outcome == "fetched" and record.url:
                urls.add(record.url)
            if record.outcome != "fetched" or record.report_id is None:
                continue
            if record.report_id in seen:
                continue
            seen.add(record.report_id)
            parsed += record.parsed_rows
            matched += record.matched_players
            unmatched += record.unmatched_players
            for name in record.unmatched_names:
                name_counts[name] = name_counts.get(name, 0) + 1
        ranked = sorted(name_counts.items(), key=lambda item: (-item[1], item[0]))
        fetched = sum(1 for item in records if item.outcome == "fetched")
        missing = sum(1 for item in records if item.outcome == "missing")
        seasons.append(
            {
                "season": season,
                "snapshot_points_needed": len(season_needs),
                "snapshot_points_completed": len(records),
                "snapshot_points_fetched": fetched,
                "snapshot_points_missing": missing,
                "snapshot_points_failed": len(season_errors),
                "unique_pdfs_fetched": len(urls),
                "parsed_rows": parsed,
                "matched_players": matched,
                "unmatched_players": unmatched,
                "match_rate": None if parsed == 0 else f"{matched}/{parsed}",
                "match_rate_numerator": matched,
                "match_rate_denominator": parsed,
                "meets_match_target": meets_match_target(matched, parsed),
                "top_unmatched_players": [
                    {"name": name, "count": count} for name, count in ranked[:TOP_UNMATCHED]
                ],
            }
        )
    return {
        "task": "SPO-186",
        "dry_run": dry_run,
        "generated_at": generated_at.astimezone(UTC).isoformat(),
        "season_window": list(season_window),
        "match_target": f"{MATCH_TARGET.numerator}/{MATCH_TARGET.denominator}",
        "min_interval_seconds": min_interval,
        "seasons": seasons,
        "errors": [_error_dict(item) for item in sorted(visible_errors, key=_error_sort)],
    }


def _require_interval(min_interval: float) -> float:
    """Reject a gap under one second. The message matches the fetcher."""
    if isinstance(min_interval, bool) or not isinstance(min_interval, int | float):
        raise ValueError(f"min_interval must be finite and >= {MIN_REQUEST_INTERVAL}")
    value = float(min_interval)
    if not math.isfinite(value) or value < MIN_REQUEST_INTERVAL:
        raise ValueError(f"min_interval must be finite and >= {MIN_REQUEST_INTERVAL}")
    return value


def _outside(path: Path, label: str) -> Path:
    """Return the absolute path, or raise when it sits inside a checkout."""
    if path_inside_repository(Path(path)):
        raise ValueError(f"injury backfill {label} path is inside the git repository")
    return Path(os.path.abspath(Path(os.path.expanduser(Path(path)))))


def _write_json(path: Path, payload: object) -> None:
    """Replace ``path`` with ``payload``. The parent directory is created."""
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=".spo186-", suffix=".tmp", dir=path.parent)
    temp_path = Path(temporary)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
        os.replace(temp_path, path)
    except Exception:
        temp_path.unlink(missing_ok=True)
        raise


def _load_checkpoint(path: Path) -> dict[str, CheckpointRecord]:
    """Read completed points. A missing file is an empty run, not an error."""
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise _CheckpointError("injury backfill checkpoint is invalid") from exc
    if not isinstance(payload, dict) or payload.get("version") != CHECKPOINT_VERSION:
        raise _CheckpointError("injury backfill checkpoint version is not supported")
    rows = payload.get("completed")
    if not isinstance(rows, list):
        raise _CheckpointError("injury backfill checkpoint is invalid")
    loaded: dict[str, CheckpointRecord] = {}
    for item in rows:
        if not isinstance(item, dict):
            raise _CheckpointError("injury backfill checkpoint is invalid")
        try:
            record = CheckpointRecord.from_dict(item)
        except (KeyError, TypeError, ValueError) as exc:
            raise _CheckpointError("injury backfill checkpoint is invalid") from exc
        loaded[_point_key(record.game_id, record.snapshot_point)] = record
    return loaded


def _checkpoint_payload(records: Sequence[CheckpointRecord]) -> dict[str, object]:
    ordered = sorted(
        records,
        key=lambda item: (
            item.target_utc,
            item.game_id,
            SNAPSHOT_POINTS.index(item.snapshot_point),
        ),
    )
    return {"version": CHECKPOINT_VERSION, "completed": [item.to_dict() for item in ordered]}


def _report_ready(conn: Any, report_id: int | None) -> bool:
    """True when this report id is still parsed in the open database."""
    if report_id is None:
        return False
    row = conn.execute(
        """
        SELECT parse_status
        FROM injury_reports
        WHERE report_id = %(report_id)s
        """,
        {"report_id": report_id},
    ).fetchone()
    if row is None:
        return False
    return row["parse_status"] in _READY


def _holds(conn: Any, record: CheckpointRecord) -> bool:
    """True when this checkpoint entry still matches the database.

    A missing PDF has no row and stays done. A fetched PDF is done only
    while that report id is still ``ok`` or ``empty_valid``. A checkpoint
    that names a deleted or failed report is fetched again.
    """
    if record.outcome == "missing":
        return True
    if record.outcome != "fetched":
        return False
    return _report_ready(conn, record.report_id)


def load_game_tips(conn: Any, seasons: Sequence[str]) -> tuple[GameTip, ...]:
    """Read games whose ``season`` is in ``seasons``, oldest tip first."""
    if not seasons:
        return ()
    rows = conn.execute(
        """
        SELECT game_id, season, tip_utc
        FROM games
        WHERE season = ANY(%(seasons)s)
        ORDER BY tip_utc, game_id
        """,
        {"seasons": list(seasons)},
    ).fetchall()
    return tuple(GameTip(int(row["game_id"]), str(row["season"]), row["tip_utc"]) for row in rows)


class _DatabaseFailure(Exception):
    """Postgres rejected one snapshot. The caller rolls that savepoint back."""

    def __init__(self, kind: str, cause: BaseException) -> None:
        self.kind = kind
        detail = str(cause).strip() or type(cause).__name__
        self.detail = detail
        super().__init__(detail)


class _OneSlotClient:
    """HTTP view of one injury-report URL.

    ``fetch_injury_report`` walks every published slot in a 24-hour window.
    The backfill walks that window itself and remembers each URL, so this
    client performs a real GET only for ``url``. An older slot answers as
    unpublished and does not sleep or open a socket. The fetcher then stores
    this URL alone, or reports it missing, and the backfill chooses the next
    URL. ``requested`` is true after that one GET.
    """

    def __init__(self, inner: InjuryReportClient, url: str) -> None:
        self._inner = inner
        self._url = url
        self.requested = False

    def get(self, url: str) -> bytes | None:
        """Return the body of ``url`` when it is the slot under test.

        Any other URL returns ``None`` without calling the inner client, so
        the fetcher stops this probe instead of downloading the lookback.
        """
        if url != self._url:
            return None
        self.requested = True
        return self._inner.get(url)


_SAVEPOINT = "SAVEPOINT injury_backfill_point"
_ROLLBACK_TO_SAVEPOINT = "ROLLBACK TO SAVEPOINT injury_backfill_point"
_RELEASE_SAVEPOINT = "RELEASE SAVEPOINT injury_backfill_point"


def _open_savepoint(conn: Any) -> None:
    """Open ``injury_backfill_point`` around one snapshot's database writes."""
    conn.execute(_SAVEPOINT)


def _release_savepoint(conn: Any) -> None:
    """Keep this snapshot's writes and drop ``injury_backfill_point``."""
    conn.execute(_RELEASE_SAVEPOINT)


def _rollback_savepoint(conn: Any) -> None:
    """Undo this snapshot's writes and drop ``injury_backfill_point``.

    After a Postgres error the connection refuses every statement except
    rollback. Rolling back to the savepoint clears that state. The next
    snapshot can run, and ``SELECT 1`` succeeds. Rows written before the
    savepoint stay in place.
    """
    conn.execute(_ROLLBACK_TO_SAVEPOINT)
    conn.execute(_RELEASE_SAVEPOINT)


def _parse_detail(outcome_status: str, unresolved: Sequence[str]) -> str:
    detail = f"parse_status={outcome_status}"
    if unresolved:
        detail = detail + ": " + ", ".join(unresolved)
    return detail


def _fetch_one_url(
    conn: Any,
    slot: datetime,
    url: str,
    *,
    client: InjuryReportClient,
    s3_client: Any,
    bucket: str,
) -> _Attempt:
    """Fetch ``url`` only and, when a PDF arrives, parse it.

    Network and HTTP failures leave the database unchanged. A PDF that
    cannot be parsed is stored with ``parse_status`` ``failed`` and is not
    treated as done. A Postgres error is raised as ``_DatabaseFailure`` so
    the caller can roll back the savepoint. That URL is not cached.
    """
    probe = _OneSlotClient(client, url)
    try:
        fetched = fetch_injury_report(
            public_from(slot),
            client=probe,
            s3_client=s3_client,
            bucket=bucket,
            conn=conn,
        )
    except psycopg.Error as exc:
        raise _DatabaseFailure("fetch", exc) from exc
    except InjuryReportHttpError as exc:
        return _Attempt(status="failed", mutated=False, error_kind="http", error_detail=str(exc))
    except InjuryReportError as exc:
        return _Attempt(status="failed", mutated=False, error_kind="fetch", error_detail=str(exc))
    if not probe.requested or (fetched.status == "ok" and fetched.url != url):
        return _Attempt(
            status="failed",
            mutated=False,
            error_kind="fetch",
            error_detail="injury report slot was not requested",
        )
    if fetched.status == "missing":
        return _Attempt(status="missing", mutated=False)
    if fetched.report_id is None:
        return _Attempt(
            status="failed",
            mutated=True,
            error_kind="fetch",
            error_detail="injury report id is missing",
        )
    try:
        outcome = parse_archived_injury_report(
            conn,
            fetched.report_id,
            s3_client=s3_client,
            bucket=bucket,
        )
    except psycopg.Error as exc:
        raise _DatabaseFailure("parse", exc) from exc
    except InjuryParseError as exc:
        return _Attempt(
            status="failed",
            mutated=True,
            error_kind="parse",
            error_detail=str(exc),
        )
    except Exception as exc:
        return _Attempt(
            status="failed",
            mutated=True,
            error_kind="parse",
            error_detail=f"{type(exc).__name__}: {exc}",
        )
    if outcome.parse_status not in _READY:
        return _Attempt(
            status="failed",
            mutated=True,
            error_kind="parse",
            error_detail=_parse_detail(outcome.parse_status, outcome.unresolved),
        )
    try:
        metrics = injury_unmatched_metrics(conn, report_id=fetched.report_id)
    except psycopg.Error as exc:
        raise _DatabaseFailure("parse", exc) from exc
    return _Attempt(
        status="fetched",
        mutated=True,
        fetch_report_id=fetched.report_id,
        fetch_url=fetched.url,
        parsed_rows=metrics.total,
        matched_players=metrics.total - metrics.unmatched,
        unmatched_players=metrics.unmatched,
        unmatched_names=tuple(item.player_raw for item in metrics.names),
    )


def _record(need: SnapshotNeed, attempt: _Attempt) -> CheckpointRecord:
    """Checkpoint row for a finished attempt."""
    if attempt.status == "missing":
        return CheckpointRecord(
            game_id=need.game_id,
            season=need.season,
            snapshot_point=need.snapshot_point,
            target_utc=need.target_utc,
            outcome="missing",
            report_id=None,
            url=None,
            parsed_rows=0,
            matched_players=0,
            unmatched_players=0,
            unmatched_names=(),
        )
    return CheckpointRecord(
        game_id=need.game_id,
        season=need.season,
        snapshot_point=need.snapshot_point,
        target_utc=need.target_utc,
        outcome="fetched",
        report_id=attempt.fetch_report_id,
        url=attempt.fetch_url,
        parsed_rows=attempt.parsed_rows,
        matched_players=attempt.matched_players,
        unmatched_players=attempt.unmatched_players,
        unmatched_names=attempt.unmatched_names,
    )


def _commit(conn: Any, enabled: bool) -> None:
    if enabled:
        conn.commit()


def _stored_attempt(conn: Any, url: str, target: datetime) -> _Attempt | None:
    """Return the ready report already stored for ``url``, when it still applies.

    ``parse_status`` must be ``ok`` or ``empty_valid``, and the report must
    be public at ``target``. A resume can then reuse that row: the
    in-memory map starts empty, and the earlier snapshot is already
    checkpointed, so this lookup is what stops a second fetch from moving
    ``published_at_et`` later. ``None`` means the URL is not reusable.
    A Postgres error is raised for the snapshot savepoint to roll back.
    """
    try:
        row = conn.execute(
            """
            SELECT report_id, url
            FROM injury_reports
            WHERE url = %(url)s
              AND parse_status = ANY(%(ready)s)
              AND published_at_et <= %(target)s
            """,
            {"url": url, "ready": sorted(_READY), "target": latest_public(target)},
        ).fetchone()
        if row is None:
            return None
        metrics = injury_unmatched_metrics(conn, report_id=int(row["report_id"]))
    except psycopg.Error as exc:
        raise _DatabaseFailure("fetch", exc) from exc
    return _Attempt(
        status="fetched",
        mutated=False,
        fetch_report_id=int(row["report_id"]),
        fetch_url=str(row["url"]),
        parsed_rows=metrics.total,
        matched_players=metrics.total - metrics.unmatched,
        unmatched_players=metrics.unmatched,
        unmatched_names=tuple(item.player_raw for item in metrics.names),
    )


def _remember(attempt: _Attempt, url: str, archived: dict[str, _Attempt]) -> None:
    """Keep a parsed PDF so a later snapshot can reuse it by URL."""
    if attempt.status == "fetched" and attempt.fetch_url:
        archived[attempt.fetch_url] = attempt
    elif attempt.status == "fetched":
        archived[url] = attempt


def _resolve_target(
    conn: Any,
    target: datetime,
    *,
    client: InjuryReportClient,
    s3_client: Any,
    bucket: str,
    archived: dict[str, _Attempt],
    missing_urls: set[str],
) -> tuple[_Attempt, bool]:
    """Walk ``candidate_slots`` and return the report in effect at ``target``.

    The walk is newest slot first, which is the order ``candidate_slots``
    already returns. A URL in ``archived`` is a PDF this run already parsed.
    It is returned immediately, and ``fetch_injury_report`` is not called.
    A URL already stored ready and public at ``target`` is loaded into
    ``archived`` and reused the same way. That lookup happens
    before ``missing_urls``: a 404 at an earlier snapshot must not hide a
    row that is public at a later snapshot. A URL in ``missing_urls`` was a 403 or 404 and is not
    requested again. The bool is true when this call wrote to the database.
    A failed URL is left out of both caches so a later snapshot can retry it.
    """
    for slot in candidate_slots(target):
        url = injury_report_url(slot)
        cached = archived.get(url)
        if cached is not None:
            return cached, False
        stored = _stored_attempt(conn, url, target)
        if stored is not None:
            archived[url] = stored
            return stored, False
        if url in missing_urls:
            continue
        attempt = _fetch_one_url(
            conn,
            slot,
            url,
            client=client,
            s3_client=s3_client,
            bucket=bucket,
        )
        if attempt.status == "missing":
            missing_urls.add(url)
            continue
        if attempt.status == "fetched":
            _remember(attempt, url, archived)
            return attempt, True
        return attempt, attempt.mutated
    return _Attempt(status="missing", mutated=False), False


def _failure(need: SnapshotNeed, kind: str, detail: str) -> BackfillError:
    return BackfillError(
        game_id=need.game_id,
        season=need.season,
        snapshot_point=need.snapshot_point,
        target_utc=need.target_utc,
        kind=kind,
        detail=detail,
    )


def run_backfill(
    conn: Any,
    *,
    report_path: Path,
    checkpoint_path: Path,
    on: date,
    bucket: str = "",
    s3_client: Any | None = None,
    seasons: Sequence[str] | None = None,
    dry_run: bool = False,
    min_interval: float = MIN_REQUEST_INTERVAL,
    transport: httpx.BaseTransport | None = None,
    sleep: Callable[[float], None] | None = None,
    clock: Callable[[], float] | None = None,
    generated_at: datetime | None = None,
    commit: bool = False,
) -> dict[str, Any]:
    """Fetch, parse, and report injury PDFs for games in the season window.

    ``report_path`` and ``checkpoint_path`` must be outside the git checkout.
    ``dry_run`` writes the report from the database and any checkpoint already
    on disk, and does not call the network. Otherwise each unfinished
    snapshot is resolved by walking ``candidate_slots``. A new URL is fetched
    with ``fetch_injury_report`` and parsed with ``parse_archived_injury_report``.
    Needs are oldest target first. A URL already parsed in this run, or
    already stored ready and public at the snapshot,
    is reused without another request, which leaves ``published_at_et`` on
    the earlier slot. Each snapshot's database work sits in savepoint
    ``injury_backfill_point``. A Postgres error rolls that savepoint back,
    records the snapshot, and does not cache the URL. The caller sets
    ``commit`` when each finished point should be durable before the next
    request. The returned dict is the same object written to ``report_path``.
    """
    interval = _require_interval(min_interval)
    report_dest = _outside(report_path, "report")
    checkpoint_dest = _outside(checkpoint_path, "checkpoint")
    if not dry_run and not str(bucket).strip():
        raise ValueError("s3 bucket is required")
    window = resolve_seasons(on, seasons)
    stamp = datetime.now(UTC) if generated_at is None else generated_at
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        raise ValueError("generated_at must be timezone-aware")
    try:
        checkpoint = _load_checkpoint(checkpoint_dest)
    except _CheckpointError as exc:
        raise ValueError(str(exc)) from exc
    needs = snapshot_needs(load_game_tips(conn, window), on=on, seasons=window)
    if dry_run:
        report = build_backfill_report(
            needs=needs,
            completed=tuple(checkpoint.values()),
            errors=(),
            season_window=window,
            dry_run=True,
            generated_at=stamp,
            min_interval=interval,
        )
        _write_json(report_dest, report)
        return report

    store = s3_client
    if store is None:
        import boto3

        store = boto3.client("s3")
    client = InjuryReportClient(
        transport=transport,
        min_interval=interval,
        sleep=time.sleep if sleep is None else sleep,
        clock=time.monotonic if clock is None else clock,
    )
    errors: list[BackfillError] = []
    archived: dict[str, _Attempt] = {}
    missing_urls: set[str] = set()
    # Oldest target first. A shared fall-back URL is archived at the earlier
    # slot. A later snapshot, including one resumed after the earlier point
    # was checkpointed, reuses that row instead of rewriting published_at_et.
    ordered = sorted(
        needs,
        key=lambda item: (
            item.target_utc,
            item.game_id,
            SNAPSHOT_POINTS.index(item.snapshot_point),
        ),
    )
    try:
        for need in ordered:
            key = _point_key(need.game_id, need.snapshot_point)
            existing = checkpoint.get(key)
            if existing is not None and _holds(conn, existing):
                continue
            _open_savepoint(conn)
            try:
                attempt, did_work = _resolve_target(
                    conn,
                    need.target_utc,
                    client=client,
                    s3_client=store,
                    bucket=bucket,
                    archived=archived,
                    missing_urls=missing_urls,
                )
            except _DatabaseFailure as failure:
                _rollback_savepoint(conn)
                errors.append(_failure(need, failure.kind, failure.detail))
                continue
            if attempt.status in {"fetched", "missing"}:
                checkpoint[key] = _record(need, attempt)
                _write_json(checkpoint_dest, _checkpoint_payload(tuple(checkpoint.values())))
            else:
                errors.append(
                    _failure(
                        need,
                        attempt.error_kind or "fetch",
                        attempt.error_detail or "injury report failed",
                    )
                )
            _release_savepoint(conn)
            if did_work:
                _commit(conn, commit)
        report = build_backfill_report(
            needs=needs,
            completed=tuple(checkpoint.values()),
            errors=tuple(errors),
            season_window=window,
            dry_run=False,
            generated_at=stamp,
            min_interval=interval,
        )
        _write_json(checkpoint_dest, _checkpoint_payload(tuple(checkpoint.values())))
        _write_json(report_dest, report)
        return report
    finally:
        client.close()
