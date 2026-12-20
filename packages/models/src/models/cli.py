"""CLI for historical walk-forward predictions.

``python -m models predict-history`` writes the JSON list that
``python -m backtest --predictions`` scores. Missing database settings print
that historical predictions were not generated and exit 0. The command does
not invent predictions. It selects on 2023-24 and 2024-25, then records the
2025-26 exam once as the holdout run.
"""

from __future__ import annotations

import argparse
import json
import os
import tempfile
from pathlib import Path

from models.artifacts import LocalArtifactStore
from models.contract import ALL_VARIANTS, CandidateSpec
from models.history import generate_historical_predictions

DEFAULT_HYPERPARAMS = {
    "n_estimators": 40,
    "max_depth": 4,
    "learning_rate": 0.1,
    "min_child_samples": 5,
    "num_leaves": 16,
    "random_state": 0,
}


def main(argv: list[str] | None = None) -> int:
    """Write historical predictions, or stop without inventing them."""
    parser = argparse.ArgumentParser(prog="models", description="Generate historical predictions")
    sub = parser.add_subparsers(dest="command", required=True)
    predict = sub.add_parser("predict-history", help="write walk-forward historical predictions")
    predict.add_argument("--output", required=True, help="JSON path for assembler predictions")
    predict.add_argument("--database-url", help="Postgres URL. Defaults to DATABASE_URL or PG*.")
    predict.add_argument("--experiment-id", default="historical-walk-forward")
    predict.add_argument("--code-sha", default="local")
    predict.add_argument("--family", default="lightgbm")
    predict.add_argument("--variant", help="One variant id. Default: all 16 variants.")
    predict.add_argument(
        "--artifact-dir",
        help="Directory for the holdout model bundle. Defaults to a temp directory.",
    )
    predict.add_argument("--n-estimators", type=int)
    predict.add_argument("--max-depth", type=int)
    predict.add_argument("--learning-rate", type=float)
    predict.add_argument("--min-child-samples", type=int)
    args = parser.parse_args(argv)
    if not args.database_url and not _has_db_settings():
        print("historical predictions were not generated: no database settings")
        return 0
    try:
        conn = _connect(args.database_url)
    except Exception as exc:
        print(f"database error: {exc}")
        return 1
    try:
        with conn:
            candidates = _candidates(args)
            store = LocalArtifactStore(_artifact_dir(args))
            rows = generate_historical_predictions(
                conn,
                candidates=candidates,
                experiment_id=args.experiment_id,
                code_sha=args.code_sha,
                store=store,
            )
            conn.commit()
    except Exception as exc:
        print(f"historical predictions were not generated: {exc}")
        return 1
    if not rows:
        print("historical predictions were not generated: no labeled rows")
        return 0
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(list(rows), indent=2) + "\n", encoding="utf-8")
    print(f"wrote {output}")
    return 0


def _has_db_settings() -> bool:
    return bool(os.environ.get("DATABASE_URL") or os.environ.get("PGDATABASE"))


def _connect(database_url: str | None):
    import psycopg
    from psycopg.rows import dict_row

    url = database_url or os.environ.get("DATABASE_URL") or ""
    if url:
        return psycopg.connect(url, row_factory=dict_row)
    return psycopg.connect(row_factory=dict_row)


def _artifact_dir(args: argparse.Namespace) -> Path:
    if args.artifact_dir:
        return Path(args.artifact_dir)
    return Path(tempfile.gettempdir()) / "sports-lab-holdout"


def _candidates(args: argparse.Namespace) -> tuple[CandidateSpec, ...]:
    hyperparams = dict(DEFAULT_HYPERPARAMS)
    if args.n_estimators is not None:
        hyperparams["n_estimators"] = args.n_estimators
    if args.max_depth is not None:
        hyperparams["max_depth"] = args.max_depth
    if args.learning_rate is not None:
        hyperparams["learning_rate"] = args.learning_rate
    if args.min_child_samples is not None:
        hyperparams["min_child_samples"] = args.min_child_samples
    variants = ALL_VARIANTS
    if args.variant:
        variants = tuple(item for item in ALL_VARIANTS if item.variant_id == args.variant)
        if not variants:
            known = ", ".join(item.variant_id for item in ALL_VARIANTS)
            raise ValueError(f"variant must be one of {known}")
    return tuple(CandidateSpec(args.family, variant, hyperparams) for variant in variants)
