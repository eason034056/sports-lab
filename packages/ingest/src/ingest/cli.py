"""Command line for schedule, box scores, checks, and injury reports."""

from __future__ import annotations

import argparse
import os
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, date, datetime
from fractions import Fraction
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus

from ingest.bdl_client import BdlClient, MissingApiKey, resolve_api_key
from ingest.box_scores import ingest_box_scores
from ingest.checks import publish_schedule, run_checks
from ingest.injury_backfill import (
    DEFAULT_CHECKPOINT_PATH,
    DEFAULT_REPORT_PATH,
    MIN_REQUEST_INTERVAL,
    as_of_date,
    run_backfill,
)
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
        "injury-backfill",
        help="backfill official injury PDFs for each game snapshot from 2020-21 on",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    backfill.add_argument("--s3-bucket", help="raw bucket that stores the PDFs")
    backfill.add_argument(
        "--report",
        type=Path,
        default=DEFAULT_REPORT_PATH,
        help="JSON coverage report; must be outside the git checkout",
    )
    backfill.add_argument(
        "--checkpoint",
        type=Path,
        default=DEFAULT_CHECKPOINT_PATH,
        help="resume file; must be outside the git checkout",
    )
    backfill.add_argument(
        "--min-interval",
        type=float,
        default=MIN_REQUEST_INTERVAL,
        help="seconds between injury-report HTTP calls",
    )
    backfill.add_argument(
        "--season",
        action="append",
        dest="seasons",
        help="limit the run to this season label; repeat to name more than one",
    )
    backfill.add_argument(
        "--on",
        help="YYYY-MM-DD used to choose the current season; default is today in Eastern time",
    )
    backfill.add_argument(
        "--dry-run",
        action="store_true",
        help="write the report from games already stored and do not fetch PDFs",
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
    needs_bdl = args.command not in {
        "check",
        "injury-report",
        "injury-parse",
        "injury-as-of",
        "injury-backfill",
    }
    owns_client = client is None and needs_bdl
    if client is None and needs_bdl:
        try:
            client = BdlClient(resolve_api_key(env))
        except MissingApiKey as exc:
            print(str(exc), file=sys.stderr)
            return 2
    clock = now if now is not None else datetime.now(UTC)
    owns_connection = connect is None
    try:
        conn = connect_from_env(env) if connect is None else connect()
    except Exception:
        if owns_client and client is not None:
            client.close()
        print("database connection is not configured", file=sys.stderr)
        return 2
    try:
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
        if owns_connection:
            conn.close()
        if owns_client and client is not None:
            client.close()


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
        report = run_backfill(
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
