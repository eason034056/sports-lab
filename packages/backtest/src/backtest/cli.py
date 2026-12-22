"""CLI for the gate report.

The command writes a gate only when predictions and lines are present. If
those inputs are missing, it says the live backtest was not run and exits 0.
Bad arguments and a database error exit non-zero. It does not invent scores.
Raw odds files are read recursively. Event-list caches under ``_events`` are
skipped. Game and player maps can come from flags, JSON files, or the database.
"""

from __future__ import annotations

import argparse
import json
import os
from datetime import UTC, datetime
from pathlib import Path

from odds_history.importer import PostgresResolver, SnapshotParseError, parse_snapshot

from backtest.assemble import lines_from_medians, run_gate_pipeline
from backtest.forward import refresh_forward_report
from backtest.lines import load_lines_from_db, medians_from_raw_payloads


def main(argv: list[str] | None = None) -> int:
    """Write a gate report from predictions and lines, or stop without inventing."""
    args_list = list(argv) if argv is not None else None
    if args_list is not None and args_list[:1] == ["forward"]:
        return _forward_main(args_list[1:])
    if args_list is None:
        import sys

        if sys.argv[1:2] == ["forward"]:
            return _forward_main(sys.argv[2:])
    parser = argparse.ArgumentParser(description="Build the 40-combo gate report")
    parser.add_argument(
        "--output-dir",
        default="backtest-output",
        help="Directory for gate.json. Not committed.",
    )
    parser.add_argument("--predictions", help="JSON list of labeled predictions.")
    parser.add_argument("--odds-dir", help="Directory of raw odds-history snapshot JSON files.")
    parser.add_argument(
        "--game-id",
        action="append",
        default=[],
        help="Map event_id=game_id. Repeatable.",
    )
    parser.add_argument(
        "--player-id",
        action="append",
        default=[],
        help="Map player name=player_id. Repeatable.",
    )
    parser.add_argument("--game-map", help="JSON object of event_id to game_id.")
    parser.add_argument("--player-map", help="JSON object of player name to player_id.")
    args = parser.parse_args(argv)
    output = Path(args.output_dir)
    if args.predictions and args.odds_dir:
        return _run_from_files(args, output)
    if args.predictions and not args.odds_dir and not _has_db_settings():
        print("live backtest was not run: predictions need --odds-dir or a database")
        return 0
    if not _has_db_settings():
        print("live backtest was not run: no database settings")
        return 0
    return _run_from_database(args, output)


def _forward_main(argv: list[str]) -> int:
    """Refresh the 2026-27 forward-test report from recorded rows."""
    parser = argparse.ArgumentParser(description="Refresh the 2026-27 forward-test report")
    parser.add_argument(
        "--output-dir",
        default="backtest-output",
        help="Directory for forward-test.json. Not committed.",
    )
    parser.add_argument(
        "--as-of",
        help="Timezone-aware timestamp. Defaults to now.",
    )
    args = parser.parse_args(argv)
    if not _has_db_settings():
        print("forward test was not run: no database settings")
        return 0
    as_of = datetime.now(UTC) if not args.as_of else _parse_as_of(args.as_of)
    try:
        import psycopg
        from psycopg.rows import dict_row
    except ImportError:
        print("forward test was not run: psycopg is unavailable")
        return 0
    url = os.environ.get("DATABASE_URL") or ""
    try:
        conn = (
            psycopg.connect(url, row_factory=dict_row)
            if url
            else psycopg.connect(row_factory=dict_row)
        )
    except Exception as exc:
        print(f"database error: {exc}")
        return 1
    try:
        with conn:
            written = refresh_forward_report(conn, output_dir=Path(args.output_dir), as_of=as_of)
            conn.commit()
    except Exception as exc:
        print(f"database error: {exc}")
        return 1
    print(f"wrote {written['report_path']}")
    return 0


def _parse_as_of(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise SystemExit("as-of must be timezone-aware")
    return parsed.astimezone(UTC)


def _has_db_settings() -> bool:
    return bool(os.environ.get("DATABASE_URL") or os.environ.get("PGDATABASE"))


def _run_from_files(args: argparse.Namespace, output: Path) -> int:
    predictions_path = Path(args.predictions)
    odds_dir = Path(args.odds_dir)
    if not predictions_path.is_file() or not odds_dir.is_dir():
        print("live backtest was not run: predictions or odds directory is missing")
        return 0
    predictions = json.loads(predictions_path.read_text(encoding="utf-8"))
    payloads = _load_snapshot_payloads(odds_dir)
    try:
        game_ids = _maps_from_args(args.game_id, args.game_map)
        player_ids = _maps_from_args(args.player_id, args.player_map)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        raise SystemExit(f"map file error: {exc}") from exc
    tip_utc_by_game = None
    if (not game_ids or not player_ids) and _has_db_settings():
        try:
            db_games, db_players, db_tips = _maps_from_database(payloads)
        except Exception as exc:
            print(f"database error: {exc}")
            return 1
        if not game_ids:
            game_ids = db_games
            tip_utc_by_game = db_tips
        if not player_ids:
            player_ids = db_players
    loaded = medians_from_raw_payloads(
        payloads,
        game_ids=game_ids,
        player_ids=player_ids,
        tip_utc_by_game=tip_utc_by_game,
    )
    if not loaded.medians or not predictions:
        print("live backtest was not run: no usable predictions or median lines")
        return 0
    now = datetime.now(UTC)
    written = run_gate_pipeline(
        predictions,
        lines_from_medians(loaded.medians),
        output_dir=output,
        as_of=now,
        decided_at=now,
    )
    print(f"wrote {written['report_path']}")
    return 0


def _run_from_database(args: argparse.Namespace, output: Path) -> int:
    try:
        import psycopg
        from psycopg.rows import dict_row
    except ImportError:
        print("live backtest was not run: psycopg is unavailable")
        return 0
    url = os.environ.get("DATABASE_URL") or ""
    try:
        conn = (
            psycopg.connect(url, row_factory=dict_row)
            if url
            else psycopg.connect(row_factory=dict_row)
        )
    except Exception as exc:
        print(f"database error: {exc}")
        return 1
    try:
        with conn:
            lines = load_lines_from_db(conn)
            n_stats = conn.execute("SELECT count(*) AS n FROM player_game_stats").fetchone()["n"]
            if not args.predictions:
                print(
                    "live backtest was not run: "
                    f"odds_median rows={len(lines)}, player_game_stats rows={n_stats}, "
                    "predictions were not provided"
                )
                return 0
            predictions = json.loads(Path(args.predictions).read_text(encoding="utf-8"))
            if not lines or not predictions:
                print("live backtest was not run: no usable predictions or median lines")
                return 0
            now = datetime.now(UTC)
            written = run_gate_pipeline(
                predictions,
                lines_from_medians(lines),
                output_dir=output,
                as_of=now,
                decided_at=now,
                conn=conn,
            )
            conn.commit()
    except Exception as exc:
        print(f"database error: {exc}")
        return 1
    print(f"wrote {written['report_path']}")
    return 0


def _load_snapshot_payloads(odds_dir: Path) -> list[dict]:
    """Read nested snapshot JSON and skip ``_events`` caches."""
    payloads: list[dict] = []
    for path in sorted(item for item in odds_dir.rglob("*.json") if item.is_file()):
        if "_events" in path.parts:
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            payloads.append({})
            continue
        payloads.append(payload if isinstance(payload, dict) else {})
    return payloads


def _maps_from_args(flag_items: list[str], map_path: str | None) -> dict[str, int]:
    mapped = _parse_map(flag_items, value_type=int)
    if not map_path:
        return mapped
    payload = json.loads(Path(map_path).read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("map file must be a JSON object")
    for key, value in payload.items():
        mapped[str(key)] = int(value)
    return mapped


def _maps_from_database(
    payloads: list[dict],
) -> tuple[dict[str, int], dict[str, int], dict[int, datetime]]:
    import psycopg
    from psycopg.rows import dict_row

    url = os.environ.get("DATABASE_URL") or ""
    conn = (
        psycopg.connect(url, row_factory=dict_row) if url else psycopg.connect(row_factory=dict_row)
    )
    game_ids: dict[str, int] = {}
    player_ids: dict[str, int] = {}
    tip_utc_by_game: dict[int, datetime] = {}
    try:
        resolver = PostgresResolver(conn)
        for payload in payloads:
            try:
                parsed = parse_snapshot(payload, source="memory")
            except (SnapshotParseError, ValueError, TypeError, KeyError):
                continue
            game_id = resolver.resolve_game(
                event_id=parsed.event_id,
                commence_time=parsed.commence_time,
                home_team=parsed.home_team,
                away_team=parsed.away_team,
                season=parsed.season,
            )
            if game_id is None:
                continue
            game_ids[parsed.event_id] = game_id
            tip = resolver.game_tip_utc(game_id)
            if tip is not None:
                tip_utc_by_game[game_id] = tip
            for observation in parsed.observations:
                player_id = resolver.resolve_player(name=observation.player_name, game_id=game_id)
                if player_id is not None:
                    player_ids[observation.player_name] = player_id
    finally:
        conn.close()
    return game_ids, player_ids, tip_utc_by_game


def _parse_map(items: list[str], *, value_type):
    mapped = {}
    for item in items:
        key, _, raw = item.partition("=")
        if not key or not raw:
            raise SystemExit(f"expected key=value, not {item}")
        mapped[key] = value_type(raw)
    return mapped
