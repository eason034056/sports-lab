"""Walk-forward defaults cannot score line-free training seasons."""

from __future__ import annotations

from datetime import date, timedelta

from models import CandidateSpec, VariantSpec, run_walk_forward_selection
from rows import labeled_row, zero_features

SHALLOW = {
    "n_estimators": 1,
    "max_depth": 1,
    "learning_rate": 1.0,
    "min_child_samples": 1,
    "num_leaves": 2,
    "random_state": 0,
}
VARIANT = VariantSpec("pooled", "mean", "direct", False)


def test_default_selection_does_not_score_training_only_seasons(conn: object) -> None:
    rows = []
    game_id = 1
    for season, line in (
        ("2020-21", None),
        ("2021-22", None),
        ("2022-23", None),
        ("2023-24", 19.5),
        ("2024-25", 19.5),
    ):
        year = int(season[:4])
        for index in range(4):
            rows.append(
                labeled_row(
                    game_id=game_id,
                    season=season,
                    game_date_et=date(year, 11, 1) + timedelta(days=index),
                    actual=20.0 + index,
                    line=line,
                    features=zero_features(20.0),
                    components={"pts": 20.0 + index},
                )
            )
            game_id += 1
    result = run_walk_forward_selection(
        conn,
        rows,
        market="pts",
        candidates=(CandidateSpec("lightgbm", VARIANT, SHALLOW),),
        experiment_id="default-eval",
        code_sha="defaults",
    )
    assert {fold.eval_season for fold in result.folds} == {"2023-24", "2024-25"}
    assert "2021-22" not in {fold.eval_season for fold in result.folds}
    assert "2022-23" not in {fold.eval_season for fold in result.folds}
    explicit_none = run_walk_forward_selection(
        conn,
        rows,
        market="pts",
        candidates=(CandidateSpec("lightgbm", VARIANT, SHALLOW),),
        experiment_id="none-eval",
        code_sha="defaults",
        eval_seasons=None,
    )
    assert {fold.eval_season for fold in explicit_none.folds} == {"2023-24", "2024-25"}
