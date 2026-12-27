"""Manual Fargate model training, 40-gate evaluation, and promotion.

Run ``python -m dispatcher.train_job``. The default mode trains on the locked
split, scores the 40 go-live gates, uploads versioned artifacts, and registers
``candidate`` rows. ``--promote`` promotes a market only when at least one of
its gates passed. ``--promote-version`` promotes one already-registered
version after the S3 bundle passes checksum validation. Nothing here opens an
EventBridge schedule.

A training run also prints one ``returns`` line per gate with the return at
posted prices and the CLV. Those numbers do not decide a gate or a promotion.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from backtest.assemble import assemble_scored_rows, lines_from_medians
from backtest.gate import gate_combos
from backtest.lines import load_lines_from_db, load_quotes_from_db
from backtest.report import ComboResult, build_combo_results
from backtest.roi import score_roi
from backtest.rows import ScoredRow
from db.constants import MARKETS, SNAPSHOT_POINTS
from models.artifacts import ArtifactIntegrityError, S3ArtifactStore
from models.cli import DEFAULT_HYPERPARAMS
from models.contract import ALL_VARIANTS, CandidateSpec, require_family, require_market
from models.dataset import TRAINING_START_SEASON
from models.history import (
    HOLDOUT_SEASON,
    VALIDATION_END_SEASON,
    generate_historical_predictions,
)
from models.model import load_model
from models.registry import (
    get_model_version,
    load_registered_model,
    promote_model_version,
    register_model,
)

from dispatcher.snapshot_task import connect

DEFAULT_EXPERIMENT_ID = "manual-train"
GATE_TOTAL = len(gate_combos())


def main(
    argv: list[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    conn: Any = None,
    s3: Any = None,
    secrets_client: Any = None,
) -> int:
    """Parse flags and run candidate training or an approved promotion."""
    parser = _parser()
    args = parser.parse_args(argv)
    runtime_env = os.environ if env is None else env
    return run_from_environment(
        runtime_env,
        args=args,
        conn=conn,
        s3=s3,
        secrets_client=secrets_client,
    )


def run_from_environment(
    env: Mapping[str, str],
    *,
    args: argparse.Namespace,
    conn: Any = None,
    s3: Any = None,
    secrets_client: Any = None,
) -> int:
    """Train, evaluate, or promote. Return 0 on success and 1 on refusal."""
    models_bucket = env.get("MODELS_BUCKET", "").strip()
    if not models_bucket:
        print("MODELS_BUCKET is required for model artifact upload", file=sys.stderr)
        return 1
    opened_conn = None
    try:
        if conn is None:
            opened_conn = connect(env, secrets_client=secrets_client)
            conn = opened_conn
        if s3 is None:
            s3 = _s3_client()
        store = S3ArtifactStore(s3, models_bucket)
        if args.promote_version:
            return _promote_existing(conn, store, args.promote_version)
        return _train_and_maybe_promote(conn, env, store, s3, args)
    except (ArtifactIntegrityError, RuntimeError, OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        _rollback(conn)
        return 1
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        _rollback(conn)
        return 1
    finally:
        if opened_conn is not None:
            opened_conn.close()


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dispatcher.train_job",
        description=(
            "Train locked-split candidates, score the 40 go-live gates, "
            "upload artifacts, and optionally promote."
        ),
    )
    parser.add_argument("--train-start-season", default=TRAINING_START_SEASON)
    parser.add_argument("--validation-end-season", default=VALIDATION_END_SEASON)
    parser.add_argument("--holdout-season", default=HOLDOUT_SEASON)
    parser.add_argument("--experiment-id", default=DEFAULT_EXPERIMENT_ID)
    parser.add_argument(
        "--version-prefix",
        help="Used as the experiment id when --experiment-id is left at the default.",
    )
    parser.add_argument("--code-sha", default="")
    parser.add_argument(
        "--markets",
        default=",".join(MARKETS),
        help="Comma-separated markets. Default: all ten markets (40 gates).",
    )
    parser.add_argument("--family", default="lightgbm")
    parser.add_argument("--variant", help="One variant id. Default: all 16 variants.")
    parser.add_argument(
        "--publish",
        action="store_true",
        help="After a successful promotion, publish public JSON when PUBLIC_DATA_BUCKET is set.",
    )
    promotion = parser.add_mutually_exclusive_group()
    promotion.add_argument(
        "--promote",
        action="store_true",
        help="After training, promote markets that cleared at least one gate.",
    )
    promotion.add_argument(
        "--promote-version",
        metavar="VERSION",
        help="Promote one registered version after verifying its S3 bundle. Does not retrain.",
    )
    return parser


def _train_and_maybe_promote(
    conn: Any,
    env: Mapping[str, str],
    store: S3ArtifactStore,
    s3: Any,
    args: argparse.Namespace,
) -> int:
    _require_locked_split(args)
    markets = _parse_markets(args.markets)
    family = require_family(args.family)
    experiment_id = _experiment_id(args)
    code_sha = args.code_sha.strip() or env.get("CODE_SHA", "").strip() or "local"
    candidates = _candidates(family, args.variant)
    predictions = generate_historical_predictions(
        conn,
        candidates=candidates,
        experiment_id=experiment_id,
        code_sha=code_sha,
        store=store,
        markets=markets,
    )
    if not predictions:
        print(
            "no labeled rows: check games.available_at vs tip-12h and odds_median coverage",
            file=sys.stderr,
        )
        return 1
    registered = _ensure_candidates(
        conn,
        store,
        experiment_id=experiment_id,
        markets=markets,
        code_sha=code_sha,
        family=family,
    )
    scored = assemble_scored_rows(predictions, lines_from_medians(load_lines_from_db(conn)))
    results = build_combo_results(scored)
    _print_summary(results, registered)
    _commit(conn)
    _print_returns(conn, scored, results)
    if not args.promote:
        return 0
    passed = [item for item in results if item.passed]
    if not passed:
        print(
            "promotion refused: 0 of "
            f"{GATE_TOTAL} gates passed; candidates stay candidate and are not live",
            file=sys.stderr,
        )
        return 1
    promoted = _promote_passing_markets(conn, store, registered, results)
    _commit(conn)
    if args.publish:
        _maybe_publish(conn, env, s3)
    print(f"promoted versions={','.join(promoted)}")
    return 0


def _promote_existing(conn: Any, store: S3ArtifactStore, version: str) -> int:
    row = get_model_version(conn, version)
    if row is None:
        print(f"unknown model version {version}", file=sys.stderr)
        return 1
    try:
        load_registered_model(conn, version, store)
    except (ArtifactIntegrityError, ValueError, KeyError, OSError) as exc:
        print(
            f"promotion refused: artifact for {version} is missing or corrupt: {exc}",
            file=sys.stderr,
        )
        return 1
    promoted = promote_model_version(conn, version, approved=True)
    _commit(conn)
    print(f"promoted version={promoted['version']} market={promoted['market']} status=live")
    return 0


def _promote_passing_markets(
    conn: Any,
    store: S3ArtifactStore,
    registered: Sequence[Mapping[str, Any]],
    results: Sequence[ComboResult],
) -> list[str]:
    passing_markets = {item.market for item in results if item.passed}
    by_market = {str(row["market"]): row for row in registered}
    promoted: list[str] = []
    for market in MARKETS:
        if market not in passing_markets:
            continue
        row = by_market.get(market)
        if row is None:
            raise ValueError(f"no candidate version registered for market {market}")
        version = str(row["version"])
        load_registered_model(conn, version, store)
        live = promote_model_version(conn, version, approved=True)
        promoted.append(str(live["version"]))
        print(f"promoted version={live['version']} market={live['market']} status=live")
    if not promoted:
        raise ValueError("promotion refused: no registered candidate matched a passing market")
    return promoted


def _ensure_candidates(
    conn: Any,
    store: S3ArtifactStore,
    *,
    experiment_id: str,
    markets: Sequence[str],
    code_sha: str,
    family: str,
) -> list[dict[str, Any]]:
    registered: list[dict[str, Any]] = []
    for market in markets:
        version = _candidate_version(experiment_id, market)
        row = get_model_version(conn, version)
        if row is None:
            uri = _artifact_uri(store, experiment_id, market)
            model = load_model(store, uri)
            row = register_model(
                conn,
                version=version,
                market=market,
                family=model.family or family,
                trained_through=model.trained_through,
                code_sha=model.code_sha or code_sha,
                feature_hash=model.feature_hash,
                metrics={"n": 0},
                s3_uri=uri,
                status="candidate",
            )
        registered.append(row)
    return registered


def _print_summary(results: Sequence[ComboResult], registered: Sequence[Mapping[str, Any]]) -> None:
    passed = sum(1 for item in results if item.passed)
    print(f"gates passed={passed}/{GATE_TOTAL}")
    for item in results:
        hit = "none" if item.hit_rate is None else f"{item.hit_rate:.4f}"
        mae = "none" if item.mae is None else f"{item.mae:.4f}"
        print(
            f"gate market={item.market} snapshot={item.snapshot_point} "
            f"passed={item.passed} n={item.n} hit_rate={hit} "
            f"ci_low={item.ci_low:.4f} mae={mae}"
        )
    versions = ",".join(str(row["version"]) for row in registered)
    statuses = ",".join(sorted({str(row["status"]) for row in registered})) or "candidate"
    print(f"candidates registered={len(registered)} versions={versions} status={statuses}")


def _print_returns(conn: Any, scored: Sequence[ScoredRow], results: Sequence[ComboResult]) -> None:
    by_combo: dict[tuple[str, str], list[ScoredRow]] = {}
    for row in scored:
        by_combo.setdefault((row.market, row.snapshot_point), []).append(row)
    for item in results:
        rows = by_combo.get((item.market, item.snapshot_point), [])
        quotes = load_quotes_from_db(
            conn,
            market=item.market,
            snapshot_point=item.snapshot_point,
            game_ids=sorted({row.game_id for row in rows}),
        )
        score = score_roi(rows, quotes)
        # The last snapshot is the close, so its picks have no later line to beat.
        has_later_line = item.snapshot_point != SNAPSHOT_POINTS[-1]
        mean_clv = item.clv.mean_clv if has_later_line else None
        clv_positive = item.clv.share_positive if has_later_line else None
        print(
            f"returns market={item.market} snapshot={item.snapshot_point} "
            f"bets={score.n_bets} unpriced={score.n_unpriced} "
            f"roi={_decimal(score.roi, '+.4f')} roi_ci_low={_decimal(score.ci_low, '+.4f')} "
            f"favorite_roi={_decimal(score.favorite_roi, '+.4f')} "
            f"clv={_decimal(mean_clv, '+.4f')} clv_positive={_decimal(clv_positive, '.4f')}"
        )


def _decimal(value: float | None, spec: str) -> str:
    return "none" if value is None else format(value, spec)


def _maybe_publish(conn: Any, env: Mapping[str, str], s3: Any) -> None:
    public_bucket = env.get("PUBLIC_DATA_BUCKET", "").strip()
    if not public_bucket:
        print("publish skipped: PUBLIC_DATA_BUCKET is unset")
        return
    from dispatcher.daily_job import _publish_public

    uploaded = _publish_public(
        conn,
        now=datetime.now(UTC),
        s3=s3,
        bucket=public_bucket,
        models_bucket=env.get("MODELS_BUCKET", "").strip(),
    )
    print(f"publish uploaded={uploaded}")


def _candidates(family: str, variant_id: str | None) -> tuple[CandidateSpec, ...]:
    variants = ALL_VARIANTS
    if variant_id:
        variants = tuple(item for item in ALL_VARIANTS if item.variant_id == variant_id)
        if not variants:
            known = ", ".join(item.variant_id for item in ALL_VARIANTS)
            raise ValueError(f"variant must be one of {known}")
    return tuple(CandidateSpec(family, variant, DEFAULT_HYPERPARAMS) for variant in variants)


def _parse_markets(raw: str) -> tuple[str, ...]:
    markets = tuple(item.strip() for item in raw.split(",") if item.strip())
    if not markets:
        raise ValueError("markets must name at least one market")
    return tuple(require_market(market) for market in markets)


def _experiment_id(args: argparse.Namespace) -> str:
    if args.experiment_id != DEFAULT_EXPERIMENT_ID:
        return str(args.experiment_id)
    prefix = (args.version_prefix or "").strip()
    return prefix or DEFAULT_EXPERIMENT_ID


def _require_locked_split(args: argparse.Namespace) -> None:
    if args.train_start_season != TRAINING_START_SEASON:
        raise ValueError(f"train-start-season must be {TRAINING_START_SEASON}")
    if args.validation_end_season != VALIDATION_END_SEASON:
        raise ValueError(f"validation-end-season must be {VALIDATION_END_SEASON}")
    if args.holdout_season != HOLDOUT_SEASON:
        raise ValueError(f"holdout-season must be {HOLDOUT_SEASON}")


def _candidate_version(experiment_id: str, market: str) -> str:
    return f"{experiment_id}:{market}:holdout"


def _artifact_uri(store: S3ArtifactStore, experiment_id: str, market: str) -> str:
    key = f"{experiment_id}/{market}/holdout"
    prefix = "/".join(part for part in (store.prefix, key) if part)
    return f"s3://{store.bucket}/{prefix}/manifest.json"


def _commit(conn: Any) -> None:
    if conn is not None and hasattr(conn, "commit"):
        conn.commit()


def _rollback(conn: Any) -> None:
    if conn is not None and hasattr(conn, "rollback"):
        conn.rollback()


def _s3_client() -> Any:
    import boto3

    return boto3.client("s3")


if __name__ == "__main__":
    raise SystemExit(main())
