"""Walk-forward historical predictions for the backtest assembler.

Training starts at 2020-21. Seasons through 2022-23 train the model and are
not used to score selection hit rate. ``H*`` is chosen on 2023-24 and
2024-25 only. 2025-26 is predicted after that choice and is not used to
pick the model. This path does not write a holdout ledger row.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime

from db.constants import MARKETS

from models.contract import CandidateSpec
from models.dataset import TRAINING_START_SEASON, build_labeled_rows
from models.model import fit_model
from models.walkforward import _season_year, _sort_rows, run_walk_forward_selection

SELECTION_LINE_SEASONS = ("2023-24", "2024-25")
VALIDATION_END_SEASON = "2024-25"
HOLDOUT_SEASON = "2025-26"
PREDICTION_SEASONS = ("2021-22", "2022-23", "2023-24", "2024-25", "2025-26")


def generate_historical_predictions(
    conn,
    *,
    candidates: Sequence[CandidateSpec],
    experiment_id: str,
    code_sha: str,
    markets: Sequence[str] | None = None,
) -> tuple[dict[str, object], ...]:
    """Return walk-forward predictions in the backtest assembler format."""
    chosen = tuple(MARKETS if markets is None else markets)
    labeled = build_labeled_rows(conn, markets=chosen)
    if not labeled:
        return ()
    output: list[dict[str, object]] = []
    for market in chosen:
        market_rows = [row for row in labeled if row.market == market]
        if not market_rows:
            continue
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
        winner = selection.winner
        for season in PREDICTION_SEASONS:
            train = [
                row
                for row in market_rows
                if _season_year(TRAINING_START_SEASON)
                <= _season_year(row.season)
                < _season_year(season)
                and _season_year(row.season) <= _season_year(VALIDATION_END_SEASON)
            ]
            target = _sort_rows([row for row in market_rows if row.season == season])
            if not train or not target:
                continue
            model = fit_model(
                train,
                market=market,
                family=winner.family,
                variant=winner.variant,
                hyperparams=dict(winner.hyperparams),
                trained_through=_trained_through(train),
                code_sha=code_sha,
                version=f"{experiment_id}:{market}:{season}",
            )
            predicted = model.predict(target)
            for row, prediction in zip(target, predicted, strict=True):
                output.append(_prediction_row(row, float(prediction), model.version))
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


def _trained_through(rows: Sequence[object]) -> date:
    return max(row.game_date_et for row in rows)


def _stamp(value: datetime) -> str:
    return value.isoformat()


def _day(value: object) -> str:
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value)
