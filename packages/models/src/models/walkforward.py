"""Expanding season-by-season selection and one holdout evaluation.

Validation folds use only seasons at or before ``validation_end_season``.
The holdout season is excluded from every training and validation fold.
For each validation season in ``2023-24`` and ``2024-25`` that has an
earlier training season, every candidate is fit on ``season < s_val`` and
scored on ``s_val``. A missing ``eval_seasons`` uses those two seasons, so
line-free training seasons are not scored.

``H*`` is chosen only from those out-of-sample metrics:

1. highest mean ``ci_low`` across validation seasons
2. highest mean ``hit_rate``
3. lowest mean ``mae``
4. lowest candidate index

Each validation season counts equally. Training error is not an input.
When ``half_life_years`` is set, a training row from a season ``gap`` years
before ``s_val`` has weight ``0.5 ** (gap / half_life_years)``.

Holdout trains the selected candidate on every season at or before
``validation_end_season``, scores ``holdout_season`` once, writes
``split='holdout_test'``, saves the bundle, and registers ``status='candidate'``.
The write takes ``pg_advisory_xact_lock`` on
``experiment_ledger:holdout:{experiment_id}:{market}`` and checks the ledger
again, so a second caller raises ``HoldoutAlreadyEvaluatedError``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date

from models.contract import CandidateSpec, HoldoutAlreadyEvaluatedError, require_market
from models.ledger import count_holdout_runs, record_experiment_run
from models.metrics import score_predictions
from models.model import TrainedModel, fit_model, save_model
from models.registry import register_model

SELECTION_LINE_SEASONS = ("2023-24", "2024-25")


@dataclass(frozen=True, slots=True)
class FoldScore:
    """One candidate's score on one validation season."""

    candidate_index: int
    eval_season: str
    metrics: Mapping[str, float | int | bool]
    predictions: tuple[float, ...]
    row_ids: tuple[tuple[int, int, str], ...]


@dataclass(frozen=True, slots=True)
class SelectionResult:
    """The validation record and the candidate chosen from it."""

    experiment_id: str
    market: str
    winner_index: int
    winner: CandidateSpec
    folds: tuple[FoldScore, ...]
    validation_end_season: str
    holdout_season: str
    code_sha: str


@dataclass(frozen=True, slots=True)
class HoldoutResult:
    """The single holdout score and the registered candidate version."""

    experiment_id: str
    market: str
    version: str
    uri: str
    metrics: Mapping[str, float | int | bool]
    run_id: str
    predictions: tuple[float, ...]


def choose_winner_index(folds: Sequence[FoldScore], n_candidates: int) -> int:
    """Return the candidate index selected from validation folds only."""
    if n_candidates < 1:
        raise ValueError("candidates must not be empty")

    def key(index: int) -> tuple[float, float, float, int]:
        mine = [fold for fold in folds if fold.candidate_index == index]
        if not mine:
            raise ValueError(f"candidate {index} has no validation folds")
        return (
            -_mean(mine, "ci_low"),
            -_mean(mine, "hit_rate"),
            _mean(mine, "mae"),
            index,
        )

    return min(range(n_candidates), key=key)


def run_walk_forward_selection(
    conn,
    rows: Sequence[object],
    *,
    market: str,
    candidates: Sequence[CandidateSpec],
    experiment_id: str,
    validation_end_season: str = "2024-25",
    holdout_season: str = "2025-26",
    eval_seasons: Sequence[str] | None = None,
    training_start_season: str = "2020-21",
    game_context: Mapping[int, Mapping[str, float]] | None = None,
    code_sha: str,
    bootstrap_seed: int = 0,
) -> SelectionResult:
    """Fit each candidate on expanding seasons and record validation runs."""
    market = require_market(market)
    if not experiment_id:
        raise ValueError("experiment_id is required")
    if not candidates:
        raise ValueError("candidates must not be empty")
    end_year = _season_year(validation_end_season)
    start_year = _season_year(training_start_season)
    usable = [
        row
        for row in rows
        if row.market == market and start_year <= _season_year(row.season) <= end_year
    ]
    seasons = sorted({row.season for row in usable}, key=_season_year)
    requested_eval = SELECTION_LINE_SEASONS if eval_seasons is None else tuple(eval_seasons)
    allowed_eval = {season for season in requested_eval if season in SELECTION_LINE_SEASONS}
    folds: list[FoldScore] = []
    for season in seasons:
        if season not in allowed_eval:
            continue
        train = [row for row in usable if _season_year(row.season) < _season_year(season)]
        validation = _sort_rows([row for row in usable if row.season == season])
        if not train or not validation:
            continue
        train_seasons = _season_list(train)
        for index, candidate in enumerate(candidates):
            model = _fit_candidate(
                train,
                candidate,
                market=market,
                reference_season=season,
                game_context=game_context,
                trained_through=_trained_through(train),
                code_sha=code_sha,
                version=f"{experiment_id}:{market}:{index}:{season}",
            )
            predictions = model.predict(validation, game_context=game_context)
            metrics = score_predictions(validation, predictions, seed=bootstrap_seed)
            record_experiment_run(
                conn,
                run_id=f"{experiment_id}:{market}:{index}:{season}:walk_forward_val",
                family=candidate.family,
                ladder_step=candidate.variant.variant_id,
                ewma=_ewma(
                    candidate,
                    market=market,
                    feature_hash=model.feature_hash,
                    train_seasons=train_seasons,
                    eval_season=season,
                    experiment_id=experiment_id,
                    candidate_index=index,
                ),
                half_life_years=candidate.half_life_years,
                split="walk_forward_val",
                metrics=metrics,
            )
            folds.append(
                FoldScore(
                    candidate_index=index,
                    eval_season=season,
                    metrics=metrics,
                    predictions=predictions,
                    row_ids=tuple(
                        (row.game_id, row.player_id, row.snapshot_point) for row in validation
                    ),
                )
            )
    if not folds:
        raise ValueError("no validation fold has an earlier training season")
    winner_index = choose_winner_index(folds, len(candidates))
    return SelectionResult(
        experiment_id=experiment_id,
        market=market,
        winner_index=winner_index,
        winner=candidates[winner_index],
        folds=tuple(folds),
        validation_end_season=validation_end_season,
        holdout_season=holdout_season,
        code_sha=code_sha,
    )


def run_holdout_evaluation(
    conn,
    rows: Sequence[object],
    *,
    selection: SelectionResult,
    store,
    artifact_key: str,
    version: str,
    game_context: Mapping[int, Mapping[str, float]] | None = None,
) -> HoldoutResult:
    """Score the selected candidate once on the holdout season and register it."""
    experiment_id = selection.experiment_id
    market = selection.market
    if count_holdout_runs(conn, experiment_id=experiment_id, market=market) > 0:
        raise HoldoutAlreadyEvaluatedError(experiment_id, market)
    end_year = _season_year(selection.validation_end_season)
    start_year = _season_year("2020-21")
    train = [
        row
        for row in rows
        if row.market == market and start_year <= _season_year(row.season) <= end_year
    ]
    holdout = _sort_rows(
        [row for row in rows if row.market == market and row.season == selection.holdout_season]
    )
    if not train:
        raise ValueError("holdout training rows are empty")
    if not holdout:
        raise ValueError("holdout rows are empty")
    model = _fit_candidate(
        train,
        selection.winner,
        market=market,
        reference_season=selection.holdout_season,
        game_context=game_context,
        trained_through=_trained_through(train),
        code_sha=selection.code_sha,
        version=version,
    )
    predictions = model.predict(holdout, game_context=game_context)
    metrics = score_predictions(holdout, predictions)
    uri = save_model(model, store, artifact_key)
    run_id = f"holdout:{experiment_id}:{market}"
    with conn.transaction():
        conn.execute(
            """
            SELECT pg_advisory_xact_lock(
                hashtextextended(
                    'experiment_ledger:holdout:' || %(experiment_id)s || ':' || %(market)s,
                    0
                )
            )
            """,
            {"experiment_id": experiment_id, "market": market},
        )
        if count_holdout_runs(conn, experiment_id=experiment_id, market=market) > 0:
            raise HoldoutAlreadyEvaluatedError(experiment_id, market)
        record_experiment_run(
            conn,
            run_id=run_id,
            family=selection.winner.family,
            ladder_step=selection.winner.variant.variant_id,
            ewma=_ewma(
                selection.winner,
                market=market,
                feature_hash=model.feature_hash,
                train_seasons=_season_list(train),
                eval_season=selection.holdout_season,
                experiment_id=experiment_id,
                candidate_index=selection.winner_index,
            ),
            half_life_years=selection.winner.half_life_years,
            split="holdout_test",
            metrics=metrics,
        )
        register_model(
            conn,
            version=version,
            market=market,
            family=model.family,
            trained_through=model.trained_through,
            code_sha=model.code_sha,
            feature_hash=model.feature_hash,
            metrics=metrics,
            s3_uri=uri,
            status="candidate",
        )
    return HoldoutResult(
        experiment_id=experiment_id,
        market=market,
        version=version,
        uri=uri,
        metrics=metrics,
        run_id=run_id,
        predictions=predictions,
    )


def _fit_candidate(
    rows: Sequence[object],
    candidate: CandidateSpec,
    *,
    market: str,
    reference_season: str,
    game_context,
    trained_through: date,
    code_sha: str,
    version: str,
) -> TrainedModel:
    weights = None
    if candidate.half_life_years is not None:
        weights = [
            _recency_weight(row.season, reference_season, candidate.half_life_years) for row in rows
        ]
    return fit_model(
        rows,
        market=market,
        family=candidate.family,
        variant=candidate.variant,
        hyperparams=dict(candidate.hyperparams),
        game_context=game_context,
        sample_weight=weights,
        trained_through=trained_through,
        code_sha=code_sha,
        version=version,
    )


def _ewma(
    candidate: CandidateSpec,
    *,
    market: str,
    feature_hash: str,
    train_seasons: list[str],
    eval_season: str,
    experiment_id: str,
    candidate_index: int,
) -> dict:
    return {
        "variant": {
            "time_point_mode": candidate.variant.time_point_mode,
            "objective": candidate.variant.objective,
            "combo_mode": candidate.variant.combo_mode,
            "include_game_context": candidate.variant.include_game_context,
        },
        "variant_id": candidate.variant.variant_id,
        "market": market,
        "hyperparams": dict(candidate.hyperparams),
        "feature_hash": feature_hash,
        "train_seasons": list(train_seasons),
        "eval_season": eval_season,
        "experiment_id": experiment_id,
        "candidate_index": candidate_index,
        "family": candidate.family,
    }


def _recency_weight(row_season: str, reference_season: str, half_life_years: float) -> float:
    if half_life_years <= 0:
        raise ValueError("half_life_years must be a positive finite float")
    gap = max(0, _season_year(reference_season) - _season_year(row_season))
    return 0.5 ** (gap / half_life_years)


def _season_year(season: str) -> int:
    head, _, _tail = season.partition("-")
    if len(head) != 4 or not head.isdigit():
        raise ValueError(f"season must look like 2024-25, not {season}")
    return int(head)


def _season_list(rows: Sequence[object]) -> list[str]:
    return sorted({row.season for row in rows}, key=_season_year)


def _row_order(row) -> tuple:
    return (row.tip_utc, row.game_id, row.player_id, row.snapshot_point)


def _sort_rows(rows: list) -> list:
    return sorted(rows, key=_row_order)


def _trained_through(rows: Sequence[object]) -> date:
    return max(row.game_date_et for row in rows)


def _mean(folds: Sequence[FoldScore], name: str) -> float:
    return sum(float(fold.metrics[name]) for fold in folds) / len(folds)
