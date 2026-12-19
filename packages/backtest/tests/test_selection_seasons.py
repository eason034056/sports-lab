"""Hit-rate selection uses 2023-24 and 2024-25 after line-free training seasons."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from backtest.exam import SELECTION_LINE_SEASONS, run_selection
from features.contract import FEATURE_NAMES
from models import CandidateSpec, VariantSpec
from models.contract import LabeledRow
from models.ledger import list_experiment_runs

SHALLOW = {
    "n_estimators": 1,
    "max_depth": 1,
    "learning_rate": 1.0,
    "min_child_samples": 1,
    "num_leaves": 2,
    "random_state": 0,
}
VARIANT = VariantSpec("pooled", "mean", "direct", False)


def _row(game_id: int, season: str, actual: float, *, line: float | None) -> LabeledRow:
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
        line=line,
        actual=actual,
        minutes=30.0,
        features=features,
        component_features={},
        components={"pts": actual},
    )


def test_selection_scores_hit_rate_only_on_line_seasons(conn: object) -> None:
    rows: list[LabeledRow] = []
    game_id = 1
    for season, line, actual in (
        ("2020-21", None, 16.0),
        ("2021-22", None, 17.0),
        ("2022-23", None, 18.0),
        ("2023-24", 19.5, 22.0),
        ("2024-25", 19.5, 21.0),
        ("2025-26", 19.5, 18.0),
    ):
        for _ in range(6):
            rows.append(_row(game_id, season, actual, line=line))
            game_id += 1
    selection = run_selection(
        conn,
        rows,
        market="pts",
        candidates=(CandidateSpec("lightgbm", VARIANT, SHALLOW),),
        experiment_id="line-seasons",
        code_sha="split",
    )
    eval_seasons = {fold.eval_season for fold in selection.folds}
    assert eval_seasons == set(SELECTION_LINE_SEASONS)
    assert "2022-23" not in eval_seasons
    assert "2025-26" not in eval_seasons
    runs = list_experiment_runs(conn, experiment_id="line-seasons", market="pts")
    train_2023 = [
        set(run["ewma"]["train_seasons"])
        for run in runs
        if run["ewma"]["eval_season"] == "2023-24"
    ]
    assert train_2023
    assert {"2020-21", "2021-22", "2022-23"} <= train_2023[0]
