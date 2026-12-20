"""Expanding walk-forward selection and the single holdout guard."""

from __future__ import annotations

import struct
import threading
import time
from datetime import date, timedelta

import psycopg
import pytest
from models import (
    CandidateSpec,
    HoldoutAlreadyEvaluatedError,
    VariantSpec,
    build_labeled_rows,
    choose_winner_index,
    count_holdout_runs,
    fit_model,
    get_model_version,
    list_experiment_runs,
    run_holdout_evaluation,
    run_walk_forward_selection,
)
from models.artifacts import LocalArtifactStore
from models.walkforward import FoldScore, SelectionResult
from psycopg.rows import dict_row
from rows import labeled_row, zero_features
from slate import seed_regression_slate, shift_season

SHALLOW = {
    "n_estimators": 1,
    "max_depth": 1,
    "learning_rate": 1.0,
    "min_child_samples": 1,
    "num_leaves": 2,
    "random_state": 0,
}
DEEP = {
    "n_estimators": 40,
    "max_depth": 12,
    "learning_rate": 1.0,
    "min_child_samples": 1,
    "num_leaves": 64,
    "random_state": 0,
}
VARIANT = VariantSpec("per_snapshot", "mean", "direct", False)


def _candidates() -> tuple[CandidateSpec, CandidateSpec]:
    return (
        CandidateSpec("lightgbm", VARIANT, SHALLOW),
        CandidateSpec("lightgbm", VARIANT, DEEP),
    )


def _row_key(row):
    return (row.tip_utc, row.game_id, row.player_id, row.snapshot_point)


def _order(rows):
    return tuple(sorted(rows, key=_row_key))


def _year(season: str) -> int:
    return int(season.split("-", 1)[0])


def _pack_folds(result, season: str | None = None):
    folds = [fold for fold in result.folds if season is None or fold.eval_season == season]
    packed = []
    for fold in sorted(folds, key=lambda item: (item.eval_season, item.candidate_index)):
        metrics = tuple(sorted((key, fold.metrics[key]) for key in fold.metrics))
        preds = tuple(struct.pack("<d", pred) for pred in fold.predictions)
        packed.append((fold.candidate_index, fold.eval_season, metrics, preds, fold.row_ids))
    return tuple(packed)


def _mean_metric(result, index: int, name: str) -> float:
    values = [fold.metrics[name] for fold in result.folds if fold.candidate_index == index]
    return sum(values) / len(values)


def _train_mae(rows, candidate: CandidateSpec, season: str) -> float:
    train = [
        row
        for row in rows
        if row.market == "pts" and _year(row.season) < _year(season) and _year(row.season) <= 2024
    ]
    model = fit_model(
        train,
        market="pts",
        family=candidate.family,
        variant=candidate.variant,
        hyperparams=dict(candidate.hyperparams),
        trained_through=date(2024, 4, 15),
        code_sha="train-mae",
        version=f"train-{season}-{candidate.hyperparams['n_estimators']}",
    )
    preds = model.predict(train)
    return sum(abs(pred - row.actual) for pred, row in zip(preds, train, strict=True)) / len(train)


def test_holdout_mutation_does_not_change_validation(conn: object) -> None:
    seed_regression_slate(conn)
    rows = build_labeled_rows(conn, markets=("pts",))
    assert len(rows) == 192
    assert {row.season for row in rows} == {"2022-23", "2023-24", "2024-25", "2025-26"}
    first = run_walk_forward_selection(
        conn,
        rows,
        market="pts",
        candidates=_candidates(),
        experiment_id="leak-holdout-a",
        code_sha="spo189",
    )
    assert {fold.eval_season for fold in first.folds} <= {"2023-24", "2024-25"}
    runs = list_experiment_runs(conn, experiment_id="leak-holdout-a", market="pts")
    assert runs
    assert {run["split"] for run in runs} == {"walk_forward_val"}
    for run in runs:
        assert "2025-26" not in run["ewma"]["train_seasons"]
        assert run["ewma"]["eval_season"] != "2025-26"
    shift_season(conn, "2025-26", pts_delta=100.0, line_delta=40.0)
    mutated = build_labeled_rows(conn, markets=("pts",))
    second = run_walk_forward_selection(
        conn,
        mutated,
        market="pts",
        candidates=_candidates(),
        experiment_id="leak-holdout-b",
        code_sha="spo189",
    )
    assert first.winner_index == second.winner_index
    assert _pack_folds(first) == _pack_folds(second)
    holdout_before = _pack_rows(rows, "2025-26")
    holdout_after = _pack_rows(mutated, "2025-26")
    assert holdout_before != holdout_after


def test_later_validation_season_does_not_change_the_earlier_fold(conn: object) -> None:
    seed_regression_slate(conn)
    rows = build_labeled_rows(conn, markets=("pts",))
    first = run_walk_forward_selection(
        conn,
        rows,
        market="pts",
        candidates=_candidates(),
        experiment_id="leak-fold-a",
        code_sha="spo189",
    )
    shift_season(conn, "2024-25", pts_delta=80.0, line_delta=30.0)
    mutated = build_labeled_rows(conn, markets=("pts",))
    second = run_walk_forward_selection(
        conn,
        mutated,
        market="pts",
        candidates=_candidates(),
        experiment_id="leak-fold-b",
        code_sha="spo189",
    )
    assert _pack_folds(first, "2023-24") == _pack_folds(second, "2023-24")
    assert _pack_rows(rows, "2024-25") != _pack_rows(mutated, "2024-25")


def test_selector_prefers_validation_when_another_candidate_fits_training(conn: object) -> None:
    seed_regression_slate(conn)
    rows = _order(build_labeled_rows(conn, markets=("pts",)))
    candidates = _candidates()
    result = run_walk_forward_selection(
        conn,
        rows,
        market="pts",
        candidates=candidates,
        experiment_id="overfit",
        code_sha="spo189",
    )
    seasons = ("2023-24", "2024-25")
    shallow_train = sum(_train_mae(rows, candidates[0], season) for season in seasons) / 2
    deep_train = sum(_train_mae(rows, candidates[1], season) for season in seasons) / 2
    assert deep_train < shallow_train
    assert _mean_metric(result, 0, "mae") < _mean_metric(result, 1, "mae")
    assert result.winner_index == 0
    assert result.winner_index == choose_winner_index(result.folds, 2)
    assert result.winner.hyperparams["n_estimators"] == 1
    train_winner = 0 if shallow_train < deep_train else 1
    assert train_winner != result.winner_index


def test_half_life_changes_the_validation_prediction(conn: object) -> None:
    rows = []
    for season, actual, start in (
        ("2022-23", 0.0, date(2022, 11, 1)),
        ("2023-24", 100.0, date(2023, 11, 1)),
        ("2024-25", 100.0, date(2024, 11, 1)),
    ):
        for index in range(8):
            day = start + timedelta(days=3 * index)
            rows.append(
                labeled_row(
                    game_id=len(rows) + 1,
                    season=season,
                    game_date_et=day,
                    actual=actual,
                    line=50.0,
                    features=zero_features(0.0),
                    components={"pts": actual},
                )
            )
    leaf = CandidateSpec("lightgbm", VARIANT, SHALLOW, half_life_years=None)
    recent = CandidateSpec("lightgbm", VARIANT, SHALLOW, half_life_years=0.25)
    result = run_walk_forward_selection(
        conn,
        rows,
        market="pts",
        candidates=(leaf, recent),
        experiment_id="half-life",
        code_sha="spo189",
    )
    fold_rows = [fold for fold in result.folds if fold.eval_season == "2024-25"]
    assert len(fold_rows) == 2
    assert abs(fold_rows[0].predictions[0] - fold_rows[1].predictions[0]) > 10
    stored = list_experiment_runs(conn, experiment_id="half-life", market="pts")
    halves = [run["half_life_years"] for run in stored if run["ewma"]["eval_season"] == "2024-25"]
    assert len(halves) == 2
    assert set(halves) == {0.25, None}


def test_holdout_runs_once_and_registers_a_candidate(conn: object, tmp_path) -> None:
    seed_regression_slate(conn)
    rows = build_labeled_rows(conn, markets=("pts",))
    selection = run_walk_forward_selection(
        conn,
        rows,
        market="pts",
        candidates=_candidates(),
        experiment_id="holdout-exp",
        code_sha="spo189",
    )
    store = LocalArtifactStore(tmp_path)
    result = run_holdout_evaluation(
        conn,
        rows,
        selection=selection,
        store=store,
        artifact_key="holdout-exp/pts",
        version="holdout-exp-pts",
    )
    assert result.market == "pts"
    assert result.version == "holdout-exp-pts"
    assert count_holdout_runs(conn, experiment_id="holdout-exp", market="pts") == 1
    recorded = list_experiment_runs(
        conn, split="holdout_test", experiment_id="holdout-exp", market="pts"
    )
    assert len(recorded) == 1
    assert recorded[0]["split"] == "holdout_test"
    assert recorded[0]["ewma"]["eval_season"] == "2025-26"
    assert "2025-26" not in recorded[0]["ewma"]["train_seasons"]
    stored = get_model_version(conn, "holdout-exp-pts")
    assert stored is not None
    assert stored["status"] == "candidate"
    assert stored["market"] == "pts"
    assert stored["family"] == selection.winner.family
    assert stored["s3_uri"] == result.uri
    with pytest.raises(HoldoutAlreadyEvaluatedError) as raised:
        run_holdout_evaluation(
            conn,
            rows,
            selection=selection,
            store=store,
            artifact_key="holdout-exp/pts-again",
            version="holdout-exp-pts-again",
        )
    assert raised.value.experiment_id == "holdout-exp"
    assert raised.value.market == "pts"
    assert count_holdout_runs(conn, experiment_id="holdout-exp", market="pts") == 1
    assert get_model_version(conn, "holdout-exp-pts-again") is None


def test_winner_tie_break_uses_ci_then_hit_rate_then_mae_then_order() -> None:
    def fold(index: int, season: str, *, ci: float, hit: float, mae: float) -> FoldScore:
        return FoldScore(
            candidate_index=index,
            eval_season=season,
            metrics={"ci_low": ci, "hit_rate": hit, "mae": mae},
            predictions=(1.0,),
            row_ids=((1, 101, "12h"),),
        )

    higher_ci = (
        fold(0, "2023-24", ci=0.4, hit=0.9, mae=0.1),
        fold(1, "2023-24", ci=0.5, hit=0.2, mae=9.0),
    )
    assert choose_winner_index(higher_ci, 2) == 1
    lower_mae = (
        fold(0, "2023-24", ci=0.4, hit=0.6, mae=2.0),
        fold(1, "2023-24", ci=0.4, hit=0.6, mae=1.0),
    )
    assert choose_winner_index(lower_mae, 2) == 1
    tied = (
        fold(0, "2023-24", ci=0.4, hit=0.6, mae=1.0),
        fold(1, "2023-24", ci=0.4, hit=0.6, mae=1.0),
    )
    assert choose_winner_index(tied, 2) == 0


def test_selection_requires_an_earlier_season(conn: object) -> None:
    rows = [
        labeled_row(
            game_id=index + 1,
            season="2024-25",
            game_date_et=date(2024, 11, 1) + timedelta(days=index),
            actual=float(index),
            features=zero_features(float(index)),
            components={"pts": float(index)},
        )
        for index in range(4)
    ]
    with pytest.raises(ValueError, match="validation"):
        run_walk_forward_selection(
            conn,
            rows,
            market="pts",
            candidates=_candidates()[:1],
            experiment_id="one-season",
            code_sha="spo189",
        )


def test_concurrent_holdout_raises_already_evaluated(migrated_database: str, tmp_path) -> None:
    rows = [
        labeled_row(
            game_id=index + 1,
            season="2024-25",
            game_date_et=date(2024, 11, 1) + timedelta(days=index),
            actual=float(12 + index),
            features=zero_features(float(12 + index)),
            components={"pts": float(12 + index)},
        )
        for index in range(4)
    ]
    rows.extend(
        labeled_row(
            game_id=index + 11,
            season="2025-26",
            game_date_et=date(2025, 11, 1) + timedelta(days=index),
            actual=float(8 + index),
            features=zero_features(float(8 + index)),
            components={"pts": float(8 + index)},
        )
        for index in range(4)
    )
    selection = SelectionResult(
        experiment_id="holdout-race",
        market="pts",
        winner_index=0,
        winner=CandidateSpec("lightgbm", VARIANT, SHALLOW),
        folds=(),
        validation_end_season="2024-25",
        holdout_season="2025-26",
        code_sha="spo189",
    )
    store = LocalArtifactStore(tmp_path)
    barrier = threading.Barrier(2)
    outcomes: list[tuple[str, object]] = []
    versions = ("holdout-race-a", "holdout-race-b")

    def evaluate(version: str) -> None:
        try:
            barrier.wait(timeout=10)
            with psycopg.connect(migrated_database, row_factory=dict_row) as connection:
                run_holdout_evaluation(
                    connection,
                    rows,
                    selection=selection,
                    store=store,
                    artifact_key=f"holdout-race/{version}",
                    version=version,
                )
            outcomes.append(("ok", version))
        except HoldoutAlreadyEvaluatedError as exc:
            outcomes.append(("held", exc.experiment_id))
        except Exception as exc:
            outcomes.append(("error", exc))

    holder = psycopg.connect(migrated_database, autocommit=True, row_factory=dict_row)
    try:
        holder.execute(
            """
            SELECT pg_advisory_lock(
                hashtextextended(
                    'experiment_ledger:holdout:' || %(experiment_id)s || ':' || %(market)s,
                    0
                )
            )
            """,
            {"experiment_id": "holdout-race", "market": "pts"},
        )
        threads = [threading.Thread(target=evaluate, args=(version,)) for version in versions]
        for thread in threads:
            thread.start()
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and _ungranted_advisory_locks(holder) < 2:
            time.sleep(0.05)
        holder.execute(
            """
            SELECT pg_advisory_unlock(
                hashtextextended(
                    'experiment_ledger:holdout:' || %(experiment_id)s || ':' || %(market)s,
                    0
                )
            )
            """,
            {"experiment_id": "holdout-race", "market": "pts"},
        )
        for thread in threads:
            thread.join(timeout=30)
        assert all(not thread.is_alive() for thread in threads)
        assert sorted(kind for kind, _detail in outcomes) == ["held", "ok"]
        with psycopg.connect(migrated_database, row_factory=dict_row) as connection:
            assert count_holdout_runs(connection, experiment_id="holdout-race", market="pts") == 1
    finally:
        holder.close()
        with psycopg.connect(migrated_database, autocommit=True) as connection:
            connection.execute(
                "DELETE FROM experiment_ledger WHERE run_id = %s",
                ("holdout:holdout-race:pts",),
            )
            connection.execute(
                "DELETE FROM model_versions WHERE version = ANY(%s)",
                (list(versions),),
            )


def _ungranted_advisory_locks(conn) -> int:
    row = conn.execute(
        """
        SELECT count(*) AS n
        FROM pg_locks
        WHERE locktype = 'advisory' AND NOT granted AND objsubid = 1
        """
    ).fetchone()
    return int(row["n"])


def _pack_rows(rows, season: str) -> bytes:
    chosen = [row for row in rows if row.season == season]
    blob = bytearray()
    for row in sorted(chosen, key=lambda item: (item.game_id, item.snapshot_point)):
        blob += struct.pack("<d", row.actual)
        blob += struct.pack("<d", float("nan") if row.line is None else row.line)
        for name in sorted(row.features):
            blob += struct.pack("<d", row.features[name])
    return bytes(blob)
