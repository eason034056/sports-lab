"""Read the measurement data from the database once and store it in S3.

Run ``python -m dispatcher.prepare_data --data-id <id>``. It builds the
labeled rows, the stored lines, and the quotes behind them, and writes one
bundle per market under ``prepared/<id>/<market>`` in ``MODELS_BUCKET``.
``dispatcher.measure_edge --data-id <id>`` then needs no database.

Only seasons through 2024-25 are kept. The database work is one read-only
transaction, so Postgres refuses a write. An id that already holds one of the
markets is refused before the database is read, and S3 never replaces a file.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from backtest.assemble import lines_from_medians
from backtest.lines import load_lines_from_db, load_quotes_from_db
from backtest.prepared import DATA_FILE, PreparedMarket, save_prepared
from backtest.roi import QuoteKey
from db.constants import MARKETS, SNAPSHOT_POINTS
from db.median import VendorQuote
from models.artifacts import S3ArtifactStore
from models.contract import require_market
from models.dataset import build_labeled_rows
from models.history import HOLDOUT_SEASON

from dispatcher.snapshot_task import connect


def main(
    argv: list[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    conn: Any = None,
    s3: Any = None,
) -> int:
    """Store every market. Return 0 on success and 1 on refusal."""
    args = _parser().parse_args(argv)
    env = os.environ if env is None else env
    opened = None
    try:
        markets = tuple(require_market(item.strip()) for item in args.markets.split(","))
        bucket = env.get("MODELS_BUCKET", "").strip()
        if not bucket:
            raise ValueError("MODELS_BUCKET is required to store prepared data")
        s3 = s3_client() if s3 is None else s3
        for market in markets:
            _require_unused(s3, bucket, prepared_key(args.data_id, market))
        if conn is None:
            conn = opened = connect(env)
        conn.execute("SET TRANSACTION READ ONLY")
        code_sha = env.get("CODE_SHA", "").strip() or "local"
        read = market_reader(conn, markets, code_sha=code_sha)
        store = S3ArtifactStore(s3, bucket)
        for market in markets:
            prepared = read(market)
            uri = save_prepared(store, prepared_key(args.data_id, market), prepared)
            print(f"prepared market={market} rows={len(prepared.rows)} uri={uri}", flush=True)
        return 0
    except (OSError, RuntimeError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    finally:
        if opened is not None:
            opened.close()


def market_reader(
    conn: Any, markets: Sequence[str], *, code_sha: str
) -> Callable[[str], PreparedMarket]:
    """Build the rows of ``markets`` and return a function that reads one of them.

    Rows, lines, and quotes from 2025-26 on are left out.
    """
    read_on = datetime.now(UTC).date()
    labeled = [
        row for row in build_labeled_rows(conn, markets=markets) if row.season < HOLDOUT_SEASON
    ]
    if not labeled:
        raise ValueError("no labeled rows: check games.available_at and player_game_stats")
    all_lines = lines_from_medians(load_lines_from_db(conn))

    def read(market: str) -> PreparedMarket:
        rows = tuple(row for row in labeled if row.market == market)
        games = {row.game_id for row in rows}
        lines = {
            key: line for key, line in all_lines.items() if key[2] == market and key[0] in games
        }
        return PreparedMarket(
            market=market,
            code_sha=code_sha,
            read_on=read_on,
            rows=rows,
            lines=lines,
            quotes=_quotes(conn, market, sorted({key[0] for key in lines})),
        )

    return read


def prepared_key(data_id: str, market: str) -> str:
    """Return the S3 key prefix of one stored market."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", data_id):
        raise ValueError(f"data-id must be letters, digits, dots, dashes, not {data_id!r}")
    return f"prepared/{data_id}/{market}"


def s3_client() -> Any:
    import boto3

    return boto3.client("s3")


def _require_unused(s3: Any, bucket: str, key: str) -> None:
    for name in ("manifest.json", DATA_FILE):
        try:
            s3.get_object(Bucket=bucket, Key=f"{key}/{name}")
        except Exception as exc:
            response = getattr(exc, "response", {})
            if response.get("ResponseMetadata", {}).get("HTTPStatusCode") != 404:
                raise
        else:
            raise FileExistsError(f"s3://{bucket}/{key} is already in use. Use a new --data-id.")


def _quotes(conn: Any, market: str, game_ids: Sequence[int]) -> dict[QuoteKey, list[VendorQuote]]:
    quotes: dict[QuoteKey, list[VendorQuote]] = {}
    for point in SNAPSHOT_POINTS:
        quotes |= load_quotes_from_db(conn, market=market, snapshot_point=point, game_ids=game_ids)
    return quotes


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dispatcher.prepare_data",
        description="Store the measurement data once. Reads the database, writes S3.",
    )
    parser.add_argument("--data-id", required=True, help="Name for this copy of the data.")
    parser.add_argument(
        "--markets",
        default=",".join(MARKETS),
        help="Comma-separated markets. Default: all ten.",
    )
    return parser


if __name__ == "__main__":
    raise SystemExit(main())
