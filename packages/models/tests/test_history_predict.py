"""Walk-forward historical predictions for the backtest assembler."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from db.constants import MARKETS, SNAPSHOT_POINTS
from history_seed import seed_history_slate
from models import CandidateSpec, VariantSpec
from models.artifacts import LocalArtifactStore
from models.history import generate_historical_predictions
from models.ledger import count_holdout_runs, list_experiment_runs

SHALLOW = {
    "n_estimators": 1,
    "max_depth": 1,
    "learning_rate": 1.0,
    "min_child_samples": 1,
    "num_leaves": 2,
    "random_state": 0,
}
VARIANT = VariantSpec("pooled", "mean", "direct", False)
CANDIDATE = CandidateSpec("lightgbm", VARIANT, SHALLOW)

SEASONS = (
    ("2020-21", date(2020, 12, 23), False),
    ("2021-22", date(2021, 11, 1), False),
    ("2022-23", date(2022, 11, 1), False),
    ("2023-24", date(2023, 11, 1), True),
    ("2024-25", date(2024, 11, 1), True),
    ("2025-26", date(2025, 11, 1), True),
)


def test_history_predictions_cover_forty_combos_and_assembler_fields(
    conn: object, tmp_path: Path
) -> None:
    seed_history_slate(conn, seasons=SEASONS, games_per_season=4, with_all_snapshots=True)
    rows = generate_historical_predictions(
        conn,
        candidates=(CANDIDATE,),
        experiment_id="hist-pred",
        code_sha="hist",
        store=LocalArtifactStore(tmp_path),
    )
    assert rows
    required = {
        "game_id",
        "player_id",
        "market",
        "snapshot_point",
        "season",
        "tip_utc",
        "as_of",
        "game_date_et",
        "actual",
        "prediction",
        "naive",
    }
    assert required <= set(rows[0])
    assert {row["market"] for row in rows} == set(MARKETS)
    assert {row["snapshot_point"] for row in rows} == set(SNAPSHOT_POINTS)
    assert {row["season"] for row in rows} == {"2025-26"}
    combos = {(row["market"], row["snapshot_point"]) for row in rows}
    assert len(combos) == 40


def test_history_selection_records_the_exam_once_as_holdout(conn: object, tmp_path: Path) -> None:
    seed_history_slate(conn, seasons=SEASONS, games_per_season=4, with_all_snapshots=True)
    store = LocalArtifactStore(tmp_path)
    generate_historical_predictions(
        conn,
        candidates=(CANDIDATE,),
        experiment_id="hist-holdout",
        code_sha="hist",
        markets=("pts",),
        store=store,
    )
    runs = list_experiment_runs(conn, experiment_id="hist-holdout", market="pts")
    assert runs
    assert {run["split"] for run in runs} == {"walk_forward_val", "holdout_test"}
    selection = [run for run in runs if run["split"] == "walk_forward_val"]
    exam = [run for run in runs if run["split"] == "holdout_test"]
    assert {run["ewma"]["eval_season"] for run in selection} <= {"2023-24", "2024-25"}
    assert {run["ewma"]["eval_season"] for run in exam} == {"2025-26"}
    for run in selection:
        assert "2025-26" not in run["ewma"]["train_seasons"]
        train = set(run["ewma"]["train_seasons"])
        if run["ewma"]["eval_season"] == "2023-24":
            assert {"2020-21", "2021-22", "2022-23"} <= train
    assert count_holdout_runs(conn, experiment_id="hist-holdout", market="pts") == 1
    generate_historical_predictions(
        conn,
        candidates=(CANDIDATE,),
        experiment_id="hist-holdout",
        code_sha="hist",
        markets=("pts",),
        store=store,
    )
    assert count_holdout_runs(conn, experiment_id="hist-holdout", market="pts") == 1
