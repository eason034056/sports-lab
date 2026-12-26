"""Command line for schedule, box scores, checks, and injury reports."""

from __future__ import annotations

import argparse
import os
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from fractions import Fraction
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus

from ingest.bdl_client import BdlAuthError, BdlClient, MissingApiKey, resolve_api_key
from ingest.box_scores import ingest_box_scores
from ingest.checks import publish_schedule, run_checks
from ingest.historical_backfill import DEFAULT_CHECKPOINT_PATH as BDL_CHECKPOINT_PATH
from ingest.historical_backfill import DEFAULT_REPORT_PATH as BDL_REPORT_PATH
from ingest.historical_backfill import (
    GAME_DURATION_BUFFER,
    BackfillPathError,
    BdlHistoricalSource,
    DryRunSource,
    Pace,
    season_starts,
)
from ingest.historical_backfill import run_backfill as run_bdl_backfill
from ingest.injury_backfill import DEFAULT_CHECKPOINT_PATH as INJURY_CHECKPOINT_PATH
from ingest.injury_backfill import DEFAULT_REPORT_PATH as INJURY_REPORT_PATH
from ingest.injury_backfill import (
    MIN_REQUEST_INTERVAL,
    as_of_date,
)
from ingest.injury_backfill import run_backfill as run_injury_backfill
from ingest.injury_parse import (
    InjuryParseError,
    parse_archived_injury_report,
    select_injury_report_as_of,
)
from ingest.injury_reports import (
    InjuryReportClient,
    InjuryReportError,
    fetch_injury_report,
)
from ingest.pipeline import run_daily, run_schedule
from ingest.schedule import (
    CompositePublisher,
    LocalSchedulePublisher,
    S3SchedulePublisher,
    recent_game_dates,
    schedule_window,
)


def build_parser() -> argparse.ArgumentParser:
    """Build the ingest command parser."""
    parser = argparse.ArgumentParser(prog="ingest")
    sub = parser.add_subparsers(dest="command", required=True)
    schedule = sub.add_parser("schedule", help="ingest today and tomorrow, then publish")
    _add_publish_args(schedule)
    box = sub.add_parser("box-scores", help="ingest box scores for recent Eastern dates")
    box.add_argument("--lookback-days", type=int, default=3)
    sub.add_parser("check", help="run data checks against the database")
    daily = sub.add_parser("daily", help="schedule, box scores, checks, and publish")
    daily.add_argument("--lookback-days", type=int, default=3)
    _add_publish_args(daily)
    injury = sub.add_parser("injury-report", help="fetch the NBA injury report for one timestamp")
    injury.add_argument("--at", required=True, help="timezone-aware ISO-8601 timestamp")
    injury.add_argument("--s3-bucket", required=True, help="raw bucket that stores the PDF")
    injury.add_argument(
        "--out",
        type=Path,
        help="also write the PDF here; the directory must be outside the git checkout",
    )
    parsed = sub.add_parser("injury-parse", help="parse an archived injury PDF into player rows")
    parsed.add_argument("--report-id", type=int, required=True)
    parsed.add_argument("--s3-bucket", help="raw bucket; required when --pdf is omitted")
    parsed.add_argument(
        "--pdf",
        type=Path,
        help="local PDF outside the git checkout; used instead of the raw bucket",
    )
    as_of = sub.add_parser("injury-as-of", help="select the injury report in effect at a timestamp")
    as_of.add_argument("--at", required=True, help="timezone-aware ISO-8601 timestamp")
    backfill = sub.add_parser(
        "backfill",
        help="backfill 2020-21 through the current season from BallDontLie",
    )
    backfill.add_argument(
        "--report",
        type=Path,
        default=BDL_REPORT_PATH,
        help="JSON coverage report written outside the git checkout",
    )
    backfill.add_argument(
        "--checkpoint",
        type=Path,
        default=BDL_CHECKPOINT_PATH,
        help="resume file written outside the git checkout",
    )
    backfill.add_argument(
        "--dry-run",
        action="store_true",
        help="use the built-in sample and skip the network and the database",
    )
    backfill.add_argument(
        "--refresh",
        action="store_true",
        help="ignore the checkpoint and upsert every unit again",
    )
    backfill.add_argument("--now", help="timezone-aware ISO-8601 clock for the current season")
    backfill.add_argument("--min-interval", type=float, default=0.25)
    backfill.add_argument("--max-retries", type=int, default=4)
    backfill.add_argument("--backoff-base", type=float, default=2.0)
    backfill.add_argument("--backoff-cap", type=float, default=60.0)
    backfill.add_argument(
        "--buffer-hours",
        type=float,
        default=GAME_DURATION_BUFFER.total_seconds() / 3600,
        help="hours added to tip_utc for historical box-score available_at",
    )
    injury_backfill = sub.add_parser(
        "injury-backfill",
        help="backfill official injury PDFs for each game snapshot from 2020-21 on",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    injury_backfill.add_argument("--s3-bucket", help="raw bucket that stores the PDFs")
    injury_backfill.add_argument(
        "--report",
        type=Path,
        default=INJURY_REPORT_PATH,
        help="JSON coverage report; must be outside the git checkout",
    )
    injury_backfill.add_argument(
        "--checkpoint",
        type=Path,
        default=INJURY_CHECKPOINT_PATH,
        help="resume file; must be outside the git checkout",
    )
    injury_backfill.add_argument(
        "--min-interval",
        type=float,
        default=MIN_REQUEST_INTERVAL,
        help="seconds between injury-report HTTP calls",
    )
    injury_backfill.add_argument(
        "--season",
        action="append",
        dest="seasons",
        help="limit the run to this season label; repeat to name more than one",
    )
    injury_backfill.add_argument(
        "--on",
        help="YYYY-MM-DD used to choose the current season; default is today in Eastern time",
    )
    injury_backfill.add_argument(
        "--dry-run",
        action="store_true",
        help="write the report from games already stored and do not fetch PDFs",
    )
    from gamelog.cli import add_arguments

    logs = sub.add_parser(
        "publish-game-logs",
        help="publish the thirty team game-log JSON files",
    )
    add_arguments(logs)
    sub.add_parser(
        "backfill-stat-teams",
        help="fill NULL player_game_stats.team_id from BallDontLie season stats",
    )
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    client: Any | None = None,
    connect: Callable[[], Any] | None = None,
    publisher: Any | None = None,
    now: datetime | None = None,
    s3_client: Any | None = None,
    commit: bool = True,
    transport: Any | None = None,
    sleep: Callable[[float], None] | None = None,
    monotonic: Callable[[], float] | None = None,
) -> int:
    """Run one subcommand. Injected clients keep tests off the network."""
    env = os.environ if env is None else env
    try:
        args = build_parser().parse_args(list(argv) if argv is not None else None)
    except SystemExit as exc:
        return int(exc.code or 0)
    dry_backfill = args.command == "backfill" and args.dry_run
    needs_bdl = (
        args.command
        not in {
            "check",
            "injury-report",
            "injury-parse",
            "injury-as-of",
            "injury-backfill",
            "publish-game-logs",
        }
        and not dry_backfill
    )
    owns_client = client is None and needs_bdl
    if client is None and needs_bdl:
        try:
            client = BdlClient(resolve_api_key(env))
        except MissingApiKey as exc:
            print(str(exc), file=sys.stderr)
            return 2
    clock = now if now is not None else datetime.now(UTC)
    if dry_backfill:
        conn = None
        owns_connection = False
    else:
        owns_connection = connect is None
        try:
            conn = connect_from_env(env) if connect is None else connect()
        except Exception:
            if owns_client and client is not None:
                client.close()
            print("database connection is not configured", file=sys.stderr)
            return 2
    try:
        if args.command == "backfill":
            return _run_backfill(
                args,
                client=client,
                conn=conn,
                now=clock,
                commit=commit,
            )
        if args.command == "injury-backfill":
            return _run_injury_backfill(
                args,
                conn,
                s3_client=s3_client,
                transport=transport,
                sleep=sleep,
                monotonic=monotonic,
                commit=commit,
                now=clock,
            )
        if args.command == "injury-parse":
            return _run_injury_parse(
                args,
                conn,
                s3_client=s3_client,
                commit=commit,
            )
        if args.command == "publish-game-logs":
            from gamelog.cli import execute

            return execute(args, conn=conn, s3_client=s3_client, now=clock)
        if args.command == "backfill-stat-teams":
            return _run_stat_team_backfill(
                client=client,
                conn=conn,
                now=clock,
                commit=commit,
            )
        if args.command == "injury-as-of":
            return _run_injury_as_of(args, conn)
        if args.command == "injury-report":
            return _run_injury_report(
                args,
                conn,
                s3_client=s3_client,
                transport=transport,
                sleep=sleep,
                monotonic=monotonic,
                commit=commit,
            )
        if args.command == "check":
            payload = {"generated_at": clock.astimezone(UTC).isoformat(), "games": []}
            report = run_checks(conn, payload)
            print(report.summary(), file=sys.stderr if not report.ok else sys.stdout)
            return 0 if report.ok else 1
        if args.command == "box-scores":
            today, _tomorrow = schedule_window(clock)
            diff = ingest_box_scores(
                conn,
                client,
                recent_game_dates(today, args.lookback_days),
                available_at=clock,
            )
            if commit:
                conn.commit()
            print(
                f"inserted={diff.inserted} updated={diff.updated} "
                f"unchanged={diff.unchanged} quarantined={diff.quarantined} "
                f"rejected={diff.rejected}"
            )
            return 1 if diff.rejected else 0
        destination = publisher if publisher is not None else _publisher_from_args(args, s3_client)
        if destination is None:
            print("schedule publish destination is not configured", file=sys.stderr)
            return 2
        if args.command == "schedule":
            payload, report = run_schedule(conn, client, now=clock)
        else:
            result = run_daily(
                conn,
                client,
                now=clock,
                lookback_days=args.lookback_days,
            )
            payload, report = result.payload, result.report
        if not report.ok:
            if commit:
                conn.rollback()
            print(report.summary(), file=sys.stderr)
            return 1
        if commit:
            conn.commit()
        publish_schedule(destination, payload, report)
        return 0
    finally:
        if owns_connection and conn is not None:
            conn.close()
        if owns_client and client is not None:
            client.close()


def _run_stat_team_backfill(
    *,
    client: Any | None,
    conn: Any | None,
    now: datetime,
    commit: bool,
) -> int:
    """Fill NULL player_game_stats.team_id values. Return 0 when the run finishes."""
    from ingest.stat_team_backfill import run_stat_team_backfill_now

    if client is None or conn is None:
        print("database connection is not configured", file=sys.stderr)
        return 2
    report = run_stat_team_backfill_now(conn, client, now=now, commit=commit)
    print(
        f"updated={report['updated']} skipped={report['skipped']} "
        f"fetched={report['fetched']} remaining_null={report['remaining_null']}"
    )
    return 0


def _run_backfill(
    args: argparse.Namespace,
    *,
    client: Any | None,
    conn: Any | None,
    now: datetime,
    commit: bool,
) -> int:
    """Run the historical backfill. Return 0 when the report is clean."""
    if args.now:
        try:
            now = _parse_timestamp(args.now)
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 2
    if (
        args.min_interval < 0
        or args.max_retries < 0
        or args.backoff_base < 0
        or args.backoff_cap < 0
    ):
        print("pacing values must be zero or greater", file=sys.stderr)
        return 2
    try:
        buffer = timedelta(hours=args.buffer_hours)
    except OverflowError:
        print("buffer hours are out of range", file=sys.stderr)
        return 2
    source: Any
    if args.dry_run:
        source = DryRunSource()
    else:
        source = BdlHistoricalSource(client)
    pace = Pace(
        min_interval=args.min_interval,
        max_retries=args.max_retries,
        backoff_base=args.backoff_base,
        backoff_cap=args.backoff_cap,
        sleep=time.sleep,
        clock=time.monotonic,
    )
    try:
        report = run_bdl_backfill(
            conn,
            source,
            seasons=season_starts(now),
            report_path=args.report,
            checkpoint_path=args.checkpoint,
            now=now,
            pace=pace,
            buffer=buffer,
            refresh=args.refresh,
            commit=commit,
        )
    except BackfillPathError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except BdlAuthError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(args.report)
    if (
        report["errors"]
        or report["duplicate_player_game_dates"]
        or not report["available_at"]["ok"]
    ):
        return 1
    return 0


def _parse_timestamp(text: str) -> datetime:
    """Parse an ISO-8601 timestamp. ``Z`` is accepted. A naive value is rejected."""
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("timestamp must be timezone-aware") from exc
    if parsed.tzinfo is None:
        raise ValueError("timestamp must be timezone-aware")
    return parsed


def _run_injury_backfill(
    args: argparse.Namespace,
    conn: Any,
    *,
    s3_client: Any | None,
    transport: Any | None,
    sleep: Callable[[float], None] | None,
    monotonic: Callable[[], float] | None,
    commit: bool,
    now: datetime,
) -> int:
    """Backfill injury PDFs. Return 0 when the report is written, 2 on a bad argument."""
    if args.on:
        try:
            on = date.fromisoformat(args.on)
        except ValueError:
            print("on must be YYYY-MM-DD", file=sys.stderr)
            return 2
    else:
        try:
            on = as_of_date(now)
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 2
    if not args.dry_run and not args.s3_bucket:
        print("s3 bucket is required", file=sys.stderr)
        return 2
    try:
        report = run_injury_backfill(
            conn,
            report_path=args.report,
            checkpoint_path=args.checkpoint,
            bucket=args.s3_bucket or "",
            s3_client=s3_client,
            on=on,
            seasons=args.seasons,
            dry_run=args.dry_run,
            min_interval=args.min_interval,
            transport=transport,
            sleep=time.sleep if sleep is None else sleep,
            clock=time.monotonic if monotonic is None else monotonic,
            generated_at=now,
            commit=commit,
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    below = [
        row["season"]
        for row in report["seasons"]
        if row["parsed_rows"] and not row["meets_match_target"]
    ]
    listed = ",".join(below) if below else "none"
    print(f"dry_run={report['dry_run']} report={args.report} below_target={listed}")
    return 0


def _run_injury_parse(
    args: argparse.Namespace,
    conn: Any,
    *,
    s3_client: Any | None,
    commit: bool,
) -> int:
    """Parse one archived PDF. Return 0 when rows are stored, 1 on a bad file, 2 on a bad path."""
    if args.pdf is None and not args.s3_bucket:
        print("s3 bucket is required", file=sys.stderr)
        return 2
    client = s3_client
    if args.pdf is None and client is None:
        client = _s3_client()
    try:
        outcome = parse_archived_injury_report(
            conn,
            args.report_id,
            s3_client=client,
            bucket=args.s3_bucket,
            local_path=args.pdf,
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except InjuryParseError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    if commit:
        conn.commit()
    if outcome.parse_status == "failed":
        print(f"report_id={outcome.report_id} parse_status=failed", file=sys.stderr)
        return 1
    rate = Fraction(outcome.unmatched, outcome.stored) if outcome.stored else Fraction(0, 1)
    print(
        f"report_id={outcome.report_id} parse_status={outcome.parse_status} "
        f"rows={outcome.stored} unmatched={outcome.unmatched} "
        f"unresolved={len(outcome.unresolved)} "
        f"rate={rate.numerator}/{rate.denominator}"
    )
    return 0


def _run_injury_as_of(args: argparse.Namespace, conn: Any) -> int:
    """Print the report in effect at ``--at``. Return 1 when none exists."""
    try:
        target = _parse_timestamp(args.at)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    selected = select_injury_report_as_of(conn, target)
    if selected is None:
        print("missing", file=sys.stderr)
        return 1
    published = selected.published_at.astimezone(UTC).isoformat()
    print(
        f"report_id={selected.report_id} published_at={published} "
        f"parse_status={selected.parse_status} s3_key={selected.s3_key}"
    )
    return 0


def _run_injury_report(
    args: argparse.Namespace,
    conn: Any,
    *,
    s3_client: Any | None,
    transport: Any | None,
    sleep: Callable[[float], None] | None,
    monotonic: Callable[[], float] | None,
    commit: bool,
) -> int:
    """Fetch one injury PDF. Return 0 when it is archived, 1 when it is missing, 2 on a bad path."""
    try:
        target = _parse_timestamp(args.at)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    http = InjuryReportClient(
        transport=transport,
        sleep=time.sleep if sleep is None else sleep,
        clock=time.monotonic if monotonic is None else monotonic,
    )
    try:
        try:
            result = fetch_injury_report(
                target,
                client=http,
                s3_client=s3_client if s3_client is not None else _s3_client(),
                bucket=args.s3_bucket,
                conn=conn,
                local_dir=getattr(args, "out", None),
            )
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        except InjuryReportError as exc:
            print(str(exc), file=sys.stderr)
            return 1
    finally:
        http.close()
    if result.status == "missing":
        print("missing", file=sys.stderr)
        return 1
    if commit:
        conn.commit()
    print(result.s3_key)
    return 0


def connect_from_env(env: Mapping[str, str]) -> Any:
    """Open a Postgres connection from ``DATABASE_URL`` or ``PG*`` variables."""
    import psycopg
    from psycopg.rows import dict_row

    url = env.get("DATABASE_URL", "").strip()
    if not url:
        user = env.get("PGUSER", "")
        password = env.get("PGPASSWORD")
        host = env.get("PGHOST", "127.0.0.1")
        port = env.get("PGPORT", "5432")
        name = env.get("PGDATABASE", "sports_lab")
        if not user or password is None:
            raise RuntimeError("database is not configured")
        url = (
            "postgresql://"
            + quote_plus(user)
            + ":"
            + quote_plus(password)
            + "@"
            + host
            + ":"
            + port
            + "/"
            + quote_plus(name)
        )
    return psycopg.connect(url, row_factory=dict_row)


def _publisher_from_args(args: argparse.Namespace, s3_client: Any | None) -> Any | None:
    publishers: list[Any] = []
    out = getattr(args, "out", None)
    bucket = getattr(args, "s3_bucket", None)
    key = getattr(args, "s3_key", "schedule.json")
    if out is not None:
        publishers.append(LocalSchedulePublisher(Path(out)))
    if bucket:
        client = s3_client if s3_client is not None else _s3_client()
        publishers.append(S3SchedulePublisher(client, bucket, key))
    if not publishers:
        return None
    if len(publishers) == 1:
        return publishers[0]
    return CompositePublisher(publishers)


def _s3_client() -> Any:
    import boto3

    return boto3.client("s3")


def _add_publish_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--out", type=Path, help="write schedule.json to this path")
    parser.add_argument("--s3-bucket", help="publish schedule.json to this bucket")
    parser.add_argument("--s3-key", default="schedule.json")


if __name__ == "__main__":
    raise SystemExit(main())
