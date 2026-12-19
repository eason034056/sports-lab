"""Walk-forward historical predictions for the backtest assembler.

Training starts at 2020-21. Seasons through 2022-23 train the model and are
not used to score selection hit rate. ``H*`` is chosen on 2023-24 and
2024-25 only. 2025-26 is the holdout exam: it is scored once, written as
``holdout_test``, and is the only season returned for the gate. Selection
seasons stay ``walk_forward_val`` and are not written as the exam.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime

from db.constants import MARKETS

from models.contract import CandidateSpec
from models.dataset import TRAINING_START_SEASON, build_labeled_rows
from models.ledger import count_holdout_runs
from models.registry import load_registered_model
from models.walkforward import _sort_rows, run_holdout_evaluation, run_walk_forward_selection

SELECTION_LINE_SEASONS = ("2023-24", "2024-25")
VALIDATION_END_SEASON = "2024-25"
HOLDOUT_SEASON = "2025-26"
PREDICTION_SEASONS = (HOLDOUT_SEASON,)


def generate_historical_predictions(
    conn,
    *,
    candidates: Sequence[CandidateSpec],
    experiment_id: str,
    code_sha: str,
    store,
    markets: Sequence[str] | None = None,
) -> tuple[dict[str, object], ...]:
    """Return 2025-26 exam predictions in the backtest assembler format."""
    if store is None:
        raise ValueError("store is required to record the holdout exam")
    chosen = tuple(MARKETS if markets is None else markets)
    labeled = build_labeled_rows(conn, markets=chosen)
    if not labeled:
        return ()
    output: list[dict[str, object]] = []
    for market in chosen:
        market_rows = [row for row in labeled if row.market == market]
        if not market_rows:
            continue
        version = f"{experiment_id}:{market}:holdout"
        if count_holdout_runs(conn, experiment_id=experiment_id, market=market) == 0:
            selection = run_walk_forward_selection(
                conn,
                market_rows,
                market=market,
                candidates=candidates,
                experiment_id=experiment_id,
                validation_end_season=VALIDATION_END_SEASON,
                holdout_season=HOLDOUT_SEASON,
                eval_seasons=SELECTION_LINE_SEASONS,
                training_start_season=TRAINING_START_SEASON,
                code_sha=code_sha,
            )
            holdout = run_holdout_evaluation(
                conn,
                market_rows,
                selection=selection,
                store=store,
                artifact_key=f"{experiment_id}/{market}/holdout",
                version=version,
            )
            model_version = holdout.version
            predicted = holdout.predictions
            target = _sort_rows([row for row in market_rows if row.season == HOLDOUT_SEASON])
        else:
            model = load_registered_model(conn, version, store)
            target = _sort_rows([row for row in market_rows if row.season == HOLDOUT_SEASON])
            predicted = model.predict(target)
            model_version = model.version
        if not target:
            continue
        for row, prediction in zip(target, predicted, strict=True):
            output.append(_prediction_row(row, float(prediction), model_version))
    output.sort(
        key=lambda row: (
            str(row["season"]),
            str(row["tip_utc"]),
            int(row["game_id"]),
            int(row["player_id"]),
            str(row["market"]),
            str(row["snapshot_point"]),
        )
    )
    return tuple(output)


def _prediction_row(row, prediction: float, model_version: str) -> dict[str, object]:
    return {
        "game_id": int(row.game_id),
        "player_id": int(row.player_id),
        "market": str(row.market),
        "snapshot_point": str(row.snapshot_point),
        "season": str(row.season),
        "tip_utc": _stamp(row.tip_utc),
        "as_of": _stamp(row.as_of),
        "game_date_et": _day(row.game_date_et),
        "actual": float(row.actual),
        "prediction": float(prediction),
        "naive": float(row.features["player_target_mean_10"]),
        "model_version": model_version,
    }


def _stamp(value: datetime) -> str:
    return value.isoformat()


def _day(value: object) -> str:
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value)
