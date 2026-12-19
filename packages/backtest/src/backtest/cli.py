"""CLI for the gate report. Live historical data is optional.

When the database has no labeled lines, the command writes nothing numeric
and exits after saying the live backtest was not run.
"""

from __future__ import annotations

import argparse
import os
from datetime import UTC, datetime
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    """Write a gate report from scored rows already in the database, or stop."""
    parser = argparse.ArgumentParser(description="Build the 40-combo gate report")
    parser.add_argument(
        "--output-dir",
        default="backtest-output",
        help="Directory for gate.json. Not committed.",
    )
    args = parser.parse_args(argv)
    output = Path(args.output_dir)
    url = os.environ.get("DATABASE_URL")
    if not url and not os.environ.get("PGDATABASE"):
        print("live backtest was not run: no database settings")
        return 0
    try:
        import psycopg
        from psycopg.rows import dict_row
    except ImportError:
        print("live backtest was not run: psycopg is unavailable")
        return 0
    conninfo = url or ""
    try:
        if conninfo:
            conn = psycopg.connect(conninfo, row_factory=dict_row)
        else:
            conn = psycopg.connect(row_factory=dict_row)
    except Exception as exc:
        print(f"live backtest was not run: {exc}")
        return 0
    try:
        with conn:
            n_lines = conn.execute("SELECT count(*) AS n FROM odds_median").fetchone()["n"]
            n_stats = conn.execute("SELECT count(*) AS n FROM player_game_stats").fetchone()["n"]
    except Exception as exc:
        print(f"live backtest was not run: {exc}")
        return 0
    if int(n_lines) == 0 or int(n_stats) == 0:
        print(
            "live backtest was not run: "
            f"odds_median rows={n_lines}, player_game_stats rows={n_stats}"
        )
        return 0
    print(
        "historical tables are present, but this command does not invent a gate. "
        f"Score labeled rows in process and call write_gate_outputs({output!s}). "
        f"as_of would be {datetime.now(UTC).isoformat()}."
    )
    return 0
