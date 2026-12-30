"""Manual Fargate model training, 40-gate evaluation, and promotion.

Run ``python -m dispatcher.train_job``. The default mode trains on the locked
split, scores the 40 go-live gates, uploads versioned artifacts, and registers
``candidate`` rows. It runs on the ``sports-lab-train`` task and never changes
what the site serves.

A training run also prints one ``returns`` line per gate with the return at
posted prices and the CLV. It stores each market's pooled return with the model,
also for a model that is already live when its experiment runs again.

``--promote-version`` makes one registered version live. It runs on the
``sports-lab-snapshot`` task, because that is the code that will load the model.
That task is too small to score a season, so it compares the stored returns of
the candidate and the live model by the rule in ``backtest.promotion``.
``--reason`` overrides that rule, never a bundle that does not load.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Mapping, Sequence
from dataclasses import asdict
from datetime import UTC, datetime
from typing import Any

from backtest.assemble import assemble_scored_rows, lines_from_medians
from backtest.gate import gate_combos
from backtest.lines import load_lines_from_db, load_quotes_from_db
from backtest.promotion import HoldoutReturn, objection, pool_return
from backtest.report import ComboResult, build_combo_results
from backtest.roi import RoiScore, score_roi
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
    add_metrics,
    get_model_version,
    list_model_versions,
    load_registered_model,
    register_model,
)
from models.retrain import switch_live_model

from dispatcher.snapshot_task import connect

DEFAULT_EXPERIMENT_ID = "manual-train"
GATE_TOTAL = len(gate_combos())
HOLDOUT_RETURN = "holdout_return"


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
    if args.reason is not None and not (args.promote_version and args.reason.strip()):
        parser.error("--reason needs --promote-version and some words")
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
            return _promote(conn, env, store, args.promote_version, reason=args.reason)
        return _train(conn, env, store, args)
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
            "and upload artifacts. Or promote one trained version."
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
        "--promote-version",
        metavar="VERSION",
        help=(
            "Promote one registered version when its bundle loads and its return is not "
            "below the live model's. Does not retrain."
        ),
    )
    parser.add_argument(
        "--reason",
        help="Promote in spite of the returns. The reason is stored with the model.",
    )
    return parser


def _train(
    conn: Any, env: Mapping[str, str], store: S3ArtifactStore, args: argparse.Namespace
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
    returns = _score_returns(conn, scored, results)
    _print_returns(returns)
    _store_returns(conn, registered, returns)
    _commit(conn)
    return 0


def _promote(
    conn: Any,
    env: Mapping[str, str],
    store: S3ArtifactStore,
    version: str,
    *,
    reason: str | None,
) -> int:
    if env.get("SERVES_LIVE_MODELS") != "true":
        print(
            f"promotion refused: {version} must be loaded by the code that will serve it. "
            "Run --promote-version on the sports-lab-snapshot task.",
            file=sys.stderr,
        )
        return 1
    row = get_model_version(conn, version)
    if row is None:
        print(f"unknown model version {version}", file=sys.stderr)
        return 1
    try:
        load_registered_model(conn, version, store)
    except (ArtifactIntegrityError, ValueError, KeyError, OSError) as exc:
        print(
            f"promotion refused: {version} did not load: {exc}",
            file=sys.stderr,
        )
        return 1
    if row["status"] == "live":
        print(f"{version} is already live")
        return 0
    live = next(iter(list_model_versions(conn, market=row["market"], status="live")), None)
    candidate_return, live_return = _stored_return(row), _stored_return(live)
    print(f"candidate version={version} {_return_text(candidate_return)}")
    print(f"live version={live['version'] if live else 'none'} {_return_text(live_return)}")
    problem = objection(candidate_return, live_return) if live else None
    if problem and reason is None:
        print(
            f"promotion refused: {version}: {problem}. Pass --reason to promote it anyway.",
            file=sys.stderr,
        )
        return 1
    switch_live_model(conn, version, approved=True)
    record = {
        "at": datetime.now(UTC).isoformat(),
        "reason": reason and reason.strip(),
        HOLDOUT_RETURN: candidate_return and asdict(candidate_return),
        "live_version": live and live["version"],
        "live_holdout_return": live_return and asdict(live_return),
    }
    add_metrics(conn, version, {"promotion": record})
    _commit(conn)
    print(f"promoted version={version} market={row['market']} status=live")
    return 0


def _stored_return(row: Mapping[str, Any] | None) -> HoldoutReturn | None:
    stored = row["metrics"].get(HOLDOUT_RETURN) if row else None
    return HoldoutReturn(**stored) if stored else None


def _return_text(result: HoldoutReturn | None) -> str:
    if result is None:
        return "return=none"
    return (
        f"season={result.season} bets={result.bets} roi={result.roi:+.4f} "
        f"gates_passed={result.gates_passed}"
    )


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


def _score_returns(
    conn: Any, scored: Sequence[ScoredRow], results: Sequence[ComboResult]
) -> list[tuple[ComboResult, RoiScore]]:
    by_combo: dict[tuple[str, str], list[ScoredRow]] = {}
    for row in scored:
        by_combo.setdefault((row.market, row.snapshot_point), []).append(row)
    returns: list[tuple[ComboResult, RoiScore]] = []
    for item in results:
        rows = by_combo.get((item.market, item.snapshot_point), [])
        quotes = load_quotes_from_db(
            conn,
            market=item.market,
            snapshot_point=item.snapshot_point,
            game_ids=sorted({row.game_id for row in rows}),
        )
        returns.append((item, score_roi(rows, quotes)))
    return returns


def _store_returns(
    conn: Any,
    registered: Sequence[Mapping[str, Any]],
    returns: Sequence[tuple[ComboResult, RoiScore]],
) -> None:
    for row in registered:
        pooled = pool_return(
            HOLDOUT_SEASON,
            [(score, item.passed) for item, score in returns if item.market == row["market"]],
        )
        if pooled is not None:
            add_metrics(conn, row["version"], {HOLDOUT_RETURN: asdict(pooled)})


def _print_returns(returns: Sequence[tuple[ComboResult, RoiScore]]) -> None:
    for item, score in returns:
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
