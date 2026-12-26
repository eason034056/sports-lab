"""Command line for the local prediction JSON publisher."""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus

from gamelog.paths import PublishPathError, ensure_outside_repository
from gamelog.publish import ActiveVersionError

from publish.publish import DataCheckError, default_version, publish_predictions


def build_parser() -> argparse.ArgumentParser:
    """Build the ``publish`` parser."""
    parser = argparse.ArgumentParser(prog="publish")
    parser.add_argument(
        "--output-dir",
        type=Path,
        required=True,
        help="directory outside the git checkout that receives data/v1",
    )
    parser.add_argument("--version", help="version directory name")
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    connect: Callable[[], Any] | None = None,
    now: datetime | None = None,
) -> int:
    """Publish active predictions to ``--output-dir``, or run ``verify``."""
    argv_list = list(argv) if argv is not None else sys.argv[1:]
    if argv_list[:1] == ["verify"]:
        from publish.invariants import verify_main

        return verify_main(argv_list[1:])
    try:
        args = build_parser().parse_args(argv_list)
    except SystemExit as exc:
        return int(exc.code or 0)
    clock = now if now is not None else datetime.now(UTC)
    try:
        ensure_outside_repository(args.output_dir)
    except PublishPathError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    conn = None
    try:
        conn = connect() if connect is not None else connect_from_env(env)
        version = args.version or default_version(clock)
        publication = publish_predictions(
            conn,
            args.output_dir,
            now=clock,
            version=version,
        )
    except (PublishPathError, ActiveVersionError, DataCheckError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        return 1
    finally:
        if conn is not None:
            conn.close()
    print(f"published version={version} date_et={publication.date_et}")
    return 0


def connect_from_env(env: Mapping[str, str] | None) -> Any:
    """Open Postgres from ``DATABASE_URL`` or the ``PG*`` variables."""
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
