"""Postgres experiment_ledger."""

from __future__ import annotations

import pytest
from models import (
    count_holdout_runs,
    get_experiment_run,
    list_experiment_runs,
    record_experiment_run,
)


def _record(conn, run_id: str, **extra):
    payload = {
        "run_id": run_id,
        "family": "lightgbm",
        "ladder_step": "pooled.mean.direct.box_only",
        "ewma": {
            "variant_id": "pooled.mean.direct.box_only",
            "market": "pts",
            "hyperparams": {"n_estimators": 4},
            "feature_hash": "a" * 64,
            "train_seasons": ["2022-23"],
            "eval_season": "2023-24",
            "experiment_id": "exp-1",
        },
        "half_life_years": 1.5,
        "split": "walk_forward_val",
        "metrics": {"mae": 2.0, "hit_rate": 0.6, "n": 8, "beat_naive_mae": False},
    }
    payload.update(extra)
    return record_experiment_run(conn, **payload)


def test_record_get_list_and_holdout_count(conn: object) -> None:
    row = _record(conn, "run-val")
    assert row["run_id"] == "run-val"
    assert row["half_life_years"] == 1.5
    assert row["ewma"]["experiment_id"] == "exp-1"
    assert row["ewma"]["market"] == "pts"
    assert row["metrics"]["mae"] == 2.0
    assert get_experiment_run(conn, "run-val")["split"] == "walk_forward_val"
    assert get_experiment_run(conn, "missing") is None
    _record(
        conn,
        "run-holdout",
        split="holdout_test",
        half_life_years=None,
        ewma={
            "variant_id": "pooled.mean.direct.box_only",
            "market": "pts",
            "experiment_id": "exp-1",
            "eval_season": "2025-26",
            "train_seasons": ["2022-23", "2023-24", "2024-25"],
            "hyperparams": {},
            "feature_hash": "a" * 64,
        },
    )
    _record(
        conn,
        "run-other",
        ewma={
            "variant_id": "pooled.mean.direct.box_only",
            "market": "reb",
            "experiment_id": "exp-2",
            "eval_season": "2023-24",
            "train_seasons": ["2022-23"],
            "hyperparams": {},
            "feature_hash": "b" * 64,
        },
    )
    assert count_holdout_runs(conn, experiment_id="exp-1", market="pts") == 1
    assert count_holdout_runs(conn, experiment_id="exp-1", market="reb") == 0
    listed = list_experiment_runs(
        conn, split="walk_forward_val", experiment_id="exp-1", market="pts"
    )
    assert [item["run_id"] for item in listed] == ["run-val"]
    stored = get_experiment_run(conn, "run-holdout")
    assert stored["half_life_years"] is None
    assert stored["split"] == "holdout_test"


def test_ledger_rejects_non_finite_values_and_unknown_splits(conn: object) -> None:
    with pytest.raises(ValueError, match="finite"):
        _record(conn, "nan-metric", metrics={"mae": float("nan")})
    with pytest.raises(ValueError, match="finite"):
        _record(conn, "inf-metric", metrics={"rmse": float("inf")})
    with pytest.raises(ValueError, match="finite"):
        _record(conn, "nan-half", half_life_years=float("nan"))
    with pytest.raises(ValueError, match="finite"):
        _record(conn, "inf-half", half_life_years=float("inf"))
    with pytest.raises(ValueError, match="split"):
        _record(conn, "bad-split", split="train")
    with pytest.raises(ValueError, match="family"):
        _record(conn, "bad-family", family="baseline")
    zero = _record(conn, "zero-half", half_life_years=0.0)
    assert zero["half_life_years"] == 0.0
    negative = _record(conn, "neg-half", half_life_years=-1.0)
    assert negative["half_life_years"] == -1.0
    assert get_experiment_run(conn, "nan-metric") is None
