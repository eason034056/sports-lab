"""Walk-forward selection through 2024-25 and a single 2025-26 holdout."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
from backtest.exam import run_holdout_exam, run_selection
from features.contract import FEATURE_NAMES
from models import CandidateSpec, HoldoutAlreadyEvaluatedError, VariantSpec
from models.artifacts import LocalArtifactStore
from models.contract import LabeledRow
from models.ledger import count_holdout_runs

SHALLOW = {
    "n_estimators": 1,
    "max_depth": 1,
    "learning_rate": 1.0,
    "min_child_samples": 1,
    "num_leaves": 2,
    "random_state": 0,
}
VARIANT = VariantSpec("pooled", "mean", "direct", False)


def _row(game_id: int, season: str, actual: float) -> LabeledRow:
    year = int(season[:4])
    day = date(year, 11, 1) + timedelta(days=game_id)
    tip = datetime(day.year, day.month, day.day, 23, 0, tzinfo=UTC)
    features = dict.fromkeys(FEATURE_NAMES, 0.0)
    features["player_target_mean_10"] = actual
    return LabeledRow(
        game_id=game_id,
        player_id=101,
        market="pts",
        snapshot_point="12h",
        season=season,
        tip_utc=tip,
        as_of=tip - timedelta(hours=12),
        game_date_et=day,
        line=19.5,
        actual=actual,
        minutes=30.0,
        features=features,
        component_features={},
        components={"pts": actual},
    )


def _season_rows() -> list[LabeledRow]:
    rows: list[LabeledRow] = []
    game_id = 1
    for season, actual in (("2023-24", 22.0), ("2024-25", 21.0), ("2025-26", 18.0)):
        for _ in range(6):
            rows.append(_row(game_id, season, actual))
            game_id += 1
    return rows


def test_selection_uses_walk_forward_and_drops_the_holdout_season(conn: object) -> None:
    rows = _season_rows()
    selection = run_selection(
        conn,
        rows,
        market="pts",
        candidates=(CandidateSpec("lightgbm", VARIANT, SHALLOW),),
        experiment_id="spo192-select",
        code_sha="abc123",
    )
    assert selection.validation_end_season == "2024-25"
    assert selection.holdout_season == "2025-26"
    eval_seasons = {fold.eval_season for fold in selection.folds}
    assert "2025-26" not in eval_seasons
    assert "2024-25" in eval_seasons


def test_holdout_runs_once_and_surfaces_the_retest_count(conn: object, tmp_path) -> None:
    rows = _season_rows()
    selection = run_selection(
        conn,
        rows,
        market="pts",
        candidates=(CandidateSpec("lightgbm", VARIANT, SHALLOW),),
        experiment_id="spo192-holdout",
        code_sha="abc123",
    )
    store = LocalArtifactStore(tmp_path)
    first = run_holdout_exam(
        conn,
        rows,
        selection=selection,
        store=store,
        artifact_key="spo192/pts",
        version="spo192-pts",
    )
    assert first.retest_count == 0
    assert first.result is not None
    assert count_holdout_runs(conn, experiment_id="spo192-holdout", market="pts") == 1
    second = run_holdout_exam(
        conn,
        rows,
        selection=selection,
        store=store,
        artifact_key="spo192/pts-again",
        version="spo192-pts-again",
    )
    assert second.result is None
    assert second.retest_count == 1
    assert second.already_evaluated is True
    with pytest.raises(HoldoutAlreadyEvaluatedError):
        from models import run_holdout_evaluation

        run_holdout_evaluation(
            conn,
            rows,
            selection=selection,
            store=store,
            artifact_key="spo192/pts-third",
            version="spo192-pts-third",
        )
