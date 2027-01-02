"""Command line: python -m odds_history download ..."""

from __future__ import annotations

import argparse
import os
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, date, datetime
from pathlib import Path

import httpx

from .client import ApiError, OddsClient, RetryExhausted, mask_secrets
from .config import (
    ASSUMED_GAMES_PER_SEASON,
    EVENTS_CALL_COST,
    MARKETS,
    NEWS_HOURS,
    NEWS_MINUTES,
    OFFSET_HOURS,
    REGIONS,
    SEASONS,
    call_cost,
    season_window,
)
from .coverage import RepoPathError, build_coverage, find_repo_root, write_coverage
from .credits import CreditGuard, CreditGuardStop
from .downloader import SeasonStats, download_events, pending_snapshots
from .events import MAX_STEP_DAYS, discover_events, load_cached_events
from .importer import SourceNotFoundError, import_snapshots, run_import
from .points import news_points, offset_points

DEFAULT_OUT = "/workspace/odds-history-raw"
EXIT_OK, EXIT_PARTIAL, EXIT_USAGE, EXIT_GUARD, EXIT_API = 0, 1, 2, 3, 4


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="odds_history")
    sub = parser.add_subparsers(dest="command", required=True)
    dl = sub.add_parser("download", help="download historical player-props snapshots")
    dl.add_argument(
        "--season",
        action="append",
        required=True,
        help="2023-24, 2024-25, 2025-26, 2026-27 or all (repeatable)",
    )
    dl.add_argument("--out", default=DEFAULT_OUT, help="raw data directory (outside git)")
    dl.add_argument(
        "--news-grid",
        action="store_true",
        help="prices before and after each hourly injury report, in place of the four points",
    )
    dl.add_argument("--limit-games", type=int)
    dl.add_argument("--event-id", action="append", default=[])
    dl.add_argument("--start-date", type=date.fromisoformat)
    dl.add_argument("--end-date", type=date.fromisoformat)
    dl.add_argument("--events-step-days", type=int, default=1)
    dl.add_argument("--dry-run", action="store_true", help="no paid calls; print an estimate")
    dl.add_argument(
        "--fetch-events",
        action="store_true",
        help="with --dry-run: allow the cheap events endpoint (1 credit per call)",
    )
    dl.add_argument("--max-credits", type=int, help="hard cap on credits spent in this run")
    dl.add_argument(
        "--max-account-used",
        type=int,
        help="hard cap on the account's x-requests-used counter (all runs together)",
    )
    dl.add_argument(
        "--min-remaining",
        type=int,
        default=0,
        help="stop before remaining credits would fall below this",
    )
    dl.add_argument("--rate-per-sec", type=float, default=1.0)
    dl.add_argument("--max-retries", type=int, default=4)

    imp = sub.add_parser("import", help="load raw snapshots into odds_raw")
    imp.add_argument("--source", default=DEFAULT_OUT, help="local directory or s3://bucket/prefix")
    imp.add_argument("--database-url", default=None, help="Postgres URL; defaults to DATABASE_URL")
    imp.add_argument("--dry-run", action="store_true", help="parse snapshots and print counts only")

    cov = sub.add_parser("coverage", help="write a season x market x snapshot coverage report")
    cov.add_argument("--source", default=DEFAULT_OUT, help="local directory or s3://bucket/prefix")
    cov.add_argument("--output", required=True, help="report path outside the git work tree")
    cov.add_argument("--format", choices=("json", "markdown", "both"), default="both")
    cov.add_argument(
        "--database-url",
        default=None,
        help="resolve games and players; omit to skip resolution",
    )
    return parser


def _fmt(n: int) -> str:
    return f"{n:,}"


def main(
    argv: Sequence[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    transport: httpx.BaseTransport | None = None,
    sleep: Callable[[float], None] = time.sleep,
    now: datetime | None = None,
) -> int:
    env = os.environ if env is None else env
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as exc:
        return int(exc.code or 0)
    if args.command == "import":
        return _cmd_import(args, env)
    if args.command == "coverage":
        return _cmd_coverage(args)
    clock = (lambda: now) if now else (lambda: datetime.now(UTC))
    out = Path(args.out)
    key = env.get("ODDS_API_KEY", "")

    def say(msg: str) -> None:
        print(mask_secrets(msg, key))

    def err(msg: str) -> None:
        print(mask_secrets(msg, key), file=sys.stderr)

    seasons = list(SEASONS) if "all" in args.season else args.season
    unknown = [s for s in seasons if s not in SEASONS]
    if unknown:
        err(f"ERROR: unknown season {unknown[0]}; choose from {', '.join(SEASONS)} or all")
        return EXIT_USAGE

    if args.events_step_days <= 0 or args.events_step_days > MAX_STEP_DAYS:
        err(f"ERROR: --events-step-days must be from 1 to {MAX_STEP_DAYS}")
        return EXIT_USAGE
    if args.start_date and args.end_date and args.start_date > args.end_date:
        err("ERROR: --start-date is after --end-date")
        return EXIT_USAGE

    def window(season: str) -> tuple[date, date]:
        return season_window(season, args.start_date, args.end_date)

    if args.dry_run:
        return _dry_run(args, seasons, window, out, key, transport, sleep, clock, say, err)

    if args.max_credits is None:
        err("ERROR: --max-credits is required for a real download")
        return EXIT_USAGE
    if not key:
        err("ERROR: ODDS_API_KEY is not set in the environment")
        return EXIT_USAGE

    points = news_points if args.news_grid else offset_points
    guard = CreditGuard(args.max_credits, args.min_remaining, args.max_account_used)
    client = _client(args, key, transport, sleep, guard)
    code = EXIT_OK
    try:
        # /v4/sports is free and reads the account counter before any paid call.
        guard.anchor(client.get("/v4/sports", {}, cost=0).headers)
        for season in seasons:
            start, end = window(season)
            events = discover_events(
                client,
                guard,
                out,
                season,
                start,
                end,
                args.events_step_days,
                clock,
                limit=args.limit_games,
                event_ids=args.event_id,
            )
            say(f"{season}: {len(events)} games found")
            stats = SeasonStats()
            try:
                stats = download_events(
                    client, guard, out, season, events, clock, points=points, log=say
                )
            finally:
                _season_summary(say, season, stats)
            if stats.failed:
                code = EXIT_PARTIAL
    except CreditGuardStop as exc:
        err(f"STOPPED by credit guard: {exc}")
        code = EXIT_GUARD
    except (RetryExhausted, ApiError) as exc:
        err(f"ERROR: {exc}")
        code = EXIT_API
    finally:
        client.close()
        remaining = "unknown" if guard.remaining is None else _fmt(guard.remaining)
        used = "unknown" if guard.account_used is None else _fmt(guard.account_used)
        say(
            f"credits used this run: {_fmt(guard.spent)} "
            f"(remaining: {remaining}, account used: {used})"
        )
    return code


def _client(args, key, transport, sleep, guard: CreditGuard | None = None) -> OddsClient:
    return OddsClient(
        key,
        transport=transport,
        min_interval=1.0 / args.rate_per_sec if args.rate_per_sec > 0 else 0.0,
        max_retries=args.max_retries,
        sleep=sleep,
        # Headerless failures are booked at the call estimate. Retries re-check the cap.
        on_error_response=guard.observe if guard else None,
        before_attempt=guard.check if guard else None,
    )


def _season_summary(say, season: str, s: SeasonStats) -> None:
    say(
        f"{season}: fetched {s.fetched}, skipped {s.skipped} already saved, "
        f"{s.before_props_start} before props history, {s.in_future} in the future, "
        f"{s.failed} failed"
    )


def _dry_run(args, seasons, window, out, key, transport, sleep, clock, say, err) -> int:
    per_call = call_cost(MARKETS, REGIONS)
    points = news_points if args.news_grid else offset_points
    per_event = NEWS_HOURS * len(NEWS_MINUTES) if args.news_grid else len(OFFSET_HOURS)
    per_game = per_call * per_event
    say(
        f"dry run: {len(MARKETS)} markets x {len(REGIONS)} region x 10 credits = {per_call} per "
        f"snapshot; {per_event} snapshots per game = {per_game} credits per game"
    )
    guard = CreditGuard(args.max_credits, args.min_remaining, args.max_account_used)
    client = None
    total = 0
    fetching = False
    try:
        if args.fetch_events:
            if args.max_credits is None:
                err("ERROR: --max-credits is required when --fetch-events spends credits")
                return EXIT_USAGE
            if not key:
                err("ERROR: --fetch-events needs ODDS_API_KEY")
                return EXIT_USAGE
            # A cap below one events call stops before any socket, including /v4/sports.
            if args.max_credits < EVENTS_CALL_COST:
                guard.check(EVENTS_CALL_COST)
            client = _client(args, key, transport, sleep, guard)
            # /v4/sports is free. Read the account counter before --max-account-used.
            guard.anchor(client.get("/v4/sports", {}, cost=0).headers)
            guard.check(EVENTS_CALL_COST)
            fetching = True
        for season in seasons:
            start, end = window(season)
            if fetching:
                assert client is not None
                say(f"{season}: fetching event lists (events endpoint, 1 credit per call)")
                events = discover_events(
                    client,
                    guard,
                    out,
                    season,
                    start,
                    end,
                    args.events_step_days,
                    clock,
                    limit=args.limit_games,
                    event_ids=args.event_id,
                )
                note = "event list fetched from the events endpoint"
                known = True
            else:
                events, cached, windows = load_cached_events(
                    out, season, start, end, args.events_step_days
                )
                if windows == 0:
                    note = "no days left in this season after the date limits"
                    known = True
                else:
                    note = f"{cached}/{windows} event-list windows cached"
                    known = cached == windows
                if args.event_id:
                    events = [e for e in events if e.id in set(args.event_id)]
            if args.limit_games:
                events = events[: args.limit_games]
            if known or events:
                left = pending_snapshots(out, season, events, clock(), points=points)
                games = f"{len(events)} games ({note})"
            else:
                games_n = args.limit_games or ASSUMED_GAMES_PER_SEASON
                left = games_n * per_event
                games = f"assumed {games_n} games (no cached event list)"
            cost = left * per_call
            total += cost
            say(f"{season}: {games}, {left} snapshots left to fetch, ~{_fmt(cost)} credits")
    except CreditGuardStop as exc:
        err(f"STOPPED by credit guard: {exc}")
        return EXIT_GUARD
    except (RetryExhausted, ApiError) as exc:
        err(f"ERROR: {exc}")
        return EXIT_API
    finally:
        if client:
            client.close()
    say(
        f"total estimated credits: {_fmt(total)} "
        "(upper bound: 10 credits for every requested market and region)"
    )
    return EXIT_OK


def _cmd_import(args, env: Mapping[str, str]) -> int:
    """Parse a raw tree. A real run appends to odds_raw and refreshes medians."""
    try:
        if args.dry_run:
            batch = import_snapshots(args.source)
            print(f"snapshots: {len(batch.snapshots)}")
            print(f"observations: {len(batch.observations)}")
            print(f"unmapped events: {len(batch.unmapped_events)}")
            print(f"unmapped players: {len(batch.unmapped_players)}")
            return EXIT_OK
        url = args.database_url or env.get("DATABASE_URL")
        if not url:
            print("ERROR: --database-url or DATABASE_URL is required", file=sys.stderr)
            return EXIT_USAGE
        import psycopg

        with psycopg.connect(url) as conn:
            result = run_import(args.source, conn)
    except SourceNotFoundError as exc:
        print(f"ERROR: source not found: {exc}", file=sys.stderr)
        return EXIT_USAGE
    snapshots = len(result.batch.snapshots) if result.batch.snapshots else result.snapshot_count
    observations = (
        len(result.batch.observations) if result.batch.observations else result.observation_count
    )
    print(f"snapshots: {snapshots}")
    print(f"observations: {observations}")
    print(f"inserted: {result.insert.inserted}")
    print(f"already stored: {result.insert.already_stored}")
    print(f"unmapped events: {len(result.batch.unmapped_events)}")
    print(f"unmapped players: {len(result.batch.unmapped_players)}")
    print(f"medians stored: {result.medians_stored}")
    return EXIT_OK


def _cmd_coverage(args) -> int:
    """Write the coverage report. Resolution runs only when --database-url is set."""
    conn = None
    try:
        resolver = None
        if args.database_url:
            import psycopg

            from .importer import PostgresResolver

            conn = psycopg.connect(args.database_url)
            resolver = PostgresResolver(conn)
        batch = import_snapshots(args.source, resolver)
    except SourceNotFoundError as exc:
        print(f"ERROR: source not found: {exc}", file=sys.stderr)
        return EXIT_USAGE
    finally:
        if conn is not None:
            conn.close()
    report = build_coverage(batch)
    try:
        written = write_coverage(
            report,
            Path(args.output),
            fmt=args.format,
            repo_root=find_repo_root(),
        )
    except RepoPathError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return EXIT_USAGE
    for path in written:
        print(path)
    return EXIT_OK
