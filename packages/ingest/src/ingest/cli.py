"""Command line: ``python -m ingest schedule|box-scores|check|daily``."""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus

from ingest.bdl_client import BdlClient, MissingApiKey, resolve_api_key
from ingest.box_scores import ingest_box_scores
from ingest.checks import publish_schedule, run_checks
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
) -> int:
    """Run one subcommand. Injected clients keep tests off the network."""
    env = os.environ if env is None else env
    try:
        args = build_parser().parse_args(list(argv) if argv is not None else None)
    except SystemExit as exc:
        return int(exc.code or 0)
    owns_client = client is None and args.command != "check"
    if client is None and args.command != "check":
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
