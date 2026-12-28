"""Command line for ``publish-game-logs``.

Run ``python -m gamelog publish-game-logs --through YYYY-MM-DD`` with
``--output-dir`` or ``--s3-bucket``. ``--dry-run`` builds and validates the
thirty files and does not write them. ``--version`` pins the directory name.
When it is omitted, the version is the through date plus a UTC stamp so a
second run keeps the previous directory.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from gamelog.build import build_team_log, parse_through
from gamelog.paths import PublishPathError, ensure_outside_repository
from gamelog.publish import (
    ActiveVersionError,
    LocalDirectoryTarget,
    S3Target,
    build_manifest,
    clean_prefix,
    default_version,
    documents_from,
)
from gamelog.query import load_log_rows
from gamelog.schema import validate_publication


def add_arguments(parser: argparse.ArgumentParser) -> None:
    """Add the publish flags shared by this module and the ingest command."""
    parser.add_argument("--through", required=True, help="last Eastern game date, YYYY-MM-DD")
    parser.add_argument(
        "--output-dir",
        type=Path,
        help="directory outside the git checkout that receives v/ and manifest.json",
    )
    parser.add_argument("--s3-bucket", help="bucket that receives the same layout")
    parser.add_argument(
        "--s3-prefix",
        default="gamelog",
        help="key prefix inside the bucket (default: gamelog)",
    )
    parser.add_argument(
        "--version",
        help="version directory name; default is the through date plus a UTC stamp",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="validate the thirty files and do not write them",
    )


def build_parser() -> argparse.ArgumentParser:
    """Build the ``gamelog`` parser. The only subcommand is ``publish-game-logs``."""
    parser = argparse.ArgumentParser(prog="gamelog")
    sub = parser.add_subparsers(dest="command", required=True)
    publish = sub.add_parser(
        "publish-game-logs",
        help="publish the thirty team game-log JSON files",
    )
    add_arguments(publish)
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    connect: Callable[[], Any] | None = None,
    s3_client: Any | None = None,
    now: datetime | None = None,
) -> int:
    """Run ``publish-game-logs``. Inject ``connect`` and ``s3_client`` in tests."""
    try:
        args = build_parser().parse_args(list(argv) if argv is not None else None)
    except SystemExit as exc:
        return int(exc.code or 0)
    clock = now if now is not None else datetime.now(UTC)
    if args.command != "publish-game-logs":
        print("unknown command", file=sys.stderr)
        return 2
    return execute(args, env=env, connect=connect, s3_client=s3_client, now=clock)


def execute(
    args: argparse.Namespace,
    *,
    env: Mapping[str, str] | None = None,
    connect: Callable[[], Any] | None = None,
    s3_client: Any | None = None,
    now: datetime | None = None,
    conn: Any | None = None,
) -> int:
    """Publish or, with ``--dry-run``, only validate.

    ``conn`` skips ``connect`` when the caller already holds a connection,
    which is how the ingest command shares its database handle.
    """
    clock = now if now is not None else datetime.now(UTC)
    try:
        through = parse_through(args.through)
    except (TypeError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    output_dir = args.output_dir
    bucket = args.s3_bucket
    if not args.dry_run and output_dir is None and not bucket:
        print("pass --output-dir or --s3-bucket", file=sys.stderr)
        return 2
    if output_dir is not None:
        try:
            ensure_outside_repository(output_dir)
        except PublishPathError as exc:
            print(str(exc), file=sys.stderr)
            return 2
    if bucket:
        try:
            clean_prefix(args.s3_prefix)
        except PublishPathError as exc:
            print(str(exc), file=sys.stderr)
            return 2
    version = args.version or default_version(through, clock)
    owns_connection = conn is None
    if conn is None:
        try:
            conn = connect() if connect is not None else connect_from_env(env)
        except Exception:
            print("database connection is not configured", file=sys.stderr)
            return 2
    try:
        rows = load_log_rows(conn, through, as_of=clock)
        logs = build_team_log(rows, through)
        documents = documents_from(logs)
        manifest = build_manifest(version, through.isoformat())
        if args.dry_run:
            validate_publication(documents, manifest)
            players = sum(len(log.players) for log in logs.values())
            print(
                f"dry-run version={version} through={through.isoformat()} "
                f"teams={len(logs)} players={players}"
            )
            return 0
        if output_dir is not None:
            LocalDirectoryTarget(output_dir).publish(version, documents, manifest)
        if bucket:
            client = s3_client if s3_client is not None else _s3_client()
            S3Target(client, bucket, args.s3_prefix).publish(version, documents, manifest)
    except (PublishPathError, ActiveVersionError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        return 1
    finally:
        if owns_connection and conn is not None:
            conn.close()
    print(f"published version={version} through={through.isoformat()}")
    return 0


def connect_from_env(env: Mapping[str, str] | None) -> Any:
    """Open Postgres from ``DATABASE_URL`` or the ``PG*`` variables."""
    import os
    from urllib.parse import quote_plus

    import psycopg
    from psycopg.rows import dict_row

    source = os.environ if env is None else env
    url = source.get("DATABASE_URL", "").strip()
    if not url:
        user = source.get("PGUSER", "")
        password = source.get("PGPASSWORD")
        host = source.get("PGHOST", "127.0.0.1")
        port = source.get("PGPORT", "5432")
        name = source.get("PGDATABASE", "sports_lab")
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


def _s3_client() -> Any:
    """Build a real S3 client. Tests pass their own client instead."""
    import boto3

    return boto3.client("s3")
