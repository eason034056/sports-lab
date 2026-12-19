"""CLI for the gate report.

The command writes a gate only when predictions and lines are present. If
those inputs are missing, it says the live backtest was not run and exits 0.
Bad arguments and a database error exit non-zero. It does not invent scores.
"""

from __future__ import annotations

import argparse
import json
import os
from datetime import UTC, datetime
from pathlib import Path

from backtest.assemble import lines_from_medians, run_gate_pipeline
from backtest.lines import load_lines_from_db, medians_from_raw_payloads


def main(argv: list[str] | None = None) -> int:
    """Write a gate report from predictions and lines, or stop without inventing."""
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


def _has_db_settings() -> bool:
    return bool(os.environ.get("DATABASE_URL") or os.environ.get("PGDATABASE"))


def _run_from_files(args: argparse.Namespace, output: Path) -> int:
    predictions_path = Path(args.predictions)
    odds_dir = Path(args.odds_dir)
    if not predictions_path.is_file() or not odds_dir.is_dir():
        print("live backtest was not run: predictions or odds directory is missing")
        return 0
    predictions = json.loads(predictions_path.read_text(encoding="utf-8"))
    payloads = [
        json.loads(path.read_text(encoding="utf-8")) for path in sorted(odds_dir.glob("*.json"))
    ]
    loaded = medians_from_raw_payloads(
        payloads,
        game_ids=_parse_map(args.game_id, value_type=int),
        player_ids=_parse_map(args.player_id, value_type=int),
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


def _parse_map(items: list[str], *, value_type):
    mapped = {}
    for item in items:
        key, _, raw = item.partition("=")
        if not key or not raw:
            raise SystemExit(f"expected key=value, not {item}")
        mapped[key] = value_type(raw)
    return mapped
