"""Variant grid, families, markets, and the line-free prediction contract."""

from __future__ import annotations

import math
from datetime import date
from pathlib import Path

import pytest
from db.constants import MARKETS
from features import FEATURE_NAMES, assert_line_free
from models import (
    ALL_VARIANTS,
    MODEL_FAMILIES,
    CandidateSpec,
    VariantSpec,
    feature_columns,
    fit_model,
)
from rows import labeled_row, signal_rows, zero_features

SMALL = {
    "n_estimators": 4,
    "max_depth": 2,
    "learning_rate": 0.5,
    "min_child_samples": 1,
    "random_state": 0,
}
DIRECT = VariantSpec(
    time_point_mode="per_snapshot",
    objective="mean",
    combo_mode="direct",
    include_game_context=False,
)


def _expected_axes() -> list[tuple[str, str, str, bool]]:
    axes: list[tuple[str, str, str, bool]] = []
    for time_point_mode in ("pooled", "per_snapshot"):
        for objective in ("mean", "median"):
            for combo_mode in ("direct", "sum_components"):
                for include_game_context in (False, True):
                    axes.append((time_point_mode, objective, combo_mode, include_game_context))
    return axes


def _fit(rows, **kwargs):
    params = {
        "market": "pts",
        "family": "lightgbm",
        "variant": DIRECT,
        "hyperparams": SMALL,
        "trained_through": date(2024, 4, 15),
        "code_sha": "grid",
        "version": "grid-v",
    }
    params.update(kwargs)
    return fit_model(rows, **params)


def test_sixteen_variants_cover_each_axis_in_order() -> None:
    assert isinstance(ALL_VARIANTS, tuple)
    assert len(ALL_VARIANTS) == 16
    got = [
        (v.time_point_mode, v.objective, v.combo_mode, v.include_game_context) for v in ALL_VARIANTS
    ]
    assert got == _expected_axes()
    assert {v.time_point_mode for v in ALL_VARIANTS} == {"pooled", "per_snapshot"}
    assert {v.objective for v in ALL_VARIANTS} == {"mean", "median"}
    assert {v.combo_mode for v in ALL_VARIANTS} == {"direct", "sum_components"}
    assert {v.include_game_context for v in ALL_VARIANTS} == {False, True}


def test_variant_ids_are_unique_and_stable() -> None:
    ids = [variant.variant_id for variant in ALL_VARIANTS]
    assert len(set(ids)) == 16
    assert ALL_VARIANTS[0].variant_id == "pooled.mean.direct.box_only"
    assert ALL_VARIANTS[-1].variant_id == "per_snapshot.median.sum_components.game_context"
    with pytest.raises(AttributeError):
        ALL_VARIANTS[0].objective = "median"  # type: ignore[misc]


def test_model_families_match_the_three_libraries() -> None:
    assert MODEL_FAMILIES == ("lightgbm", "xgboost", "catboost")
    with pytest.raises(ValueError, match="family"):
        CandidateSpec(family="baseline", variant=DIRECT, hyperparams={})
    with pytest.raises(ValueError, match="half_life"):
        CandidateSpec(
            family="lightgbm", variant=DIRECT, hyperparams={}, half_life_years=float("nan")
        )
    with pytest.raises(ValueError, match="half_life"):
        CandidateSpec(family="lightgbm", variant=DIRECT, hyperparams={}, half_life_years=0.0)


def test_predictions_are_one_finite_float_for_every_market_and_family() -> None:
    src = Path(__file__).resolve().parents[1] / "src"
    text = "\n".join(path.read_text() for path in sorted(src.rglob("*.py")))
    assert "p_over" not in text
    for market in MARKETS:
        rows = signal_rows(market=market)
        model = _fit(rows, market=market, version=f"m-{market}")
        preds = model.predict(rows)
        assert isinstance(preds, tuple)
        assert len(preds) == len(rows)
        assert all(type(pred) is float and math.isfinite(pred) for pred in preds)
    rows = signal_rows()
    for family in MODEL_FAMILIES:
        model = _fit(rows, family=family, version=f"fam-{family}")
        preds = model.predict(rows)
        assert len(preds) == len(rows)
        assert all(type(pred) is float and math.isfinite(pred) for pred in preds)


def test_line_value_is_not_a_feature_and_banned_names_raise() -> None:
    rows = signal_rows()
    model = _fit(rows)
    assert "line" not in "".join(model.feature_names).casefold()
    assert model.feature_hash
    assert len(model.feature_hash) == 64
    moved = [labeled_row(**{**_as_kwargs(row), "line": row.line + 100}) for row in rows]
    assert model.predict(moved) == model.predict(rows)
    poisoned = []
    for row in rows:
        features = dict(row.features)
        features["closing_line"] = 1.0
        poisoned.append(labeled_row(**{**_as_kwargs(row), "features": features}))
    with pytest.raises(ValueError, match="line"):
        _fit(poisoned, version="bad-fit")
    with pytest.raises(ValueError, match="line"):
        model.predict(poisoned)


def test_mean_and_median_objectives_disagree_on_skewed_labels() -> None:
    constant = []
    for index in range(8):
        actual = 0.0 if index < 7 else 30.0
        constant.append(
            labeled_row(
                game_id=index + 1,
                actual=actual,
                features=zero_features(0.0),
                components={"pts": actual},
                line=1.0,
            )
        )
    jittered = []
    for index, row in enumerate(constant):
        features = zero_features(0.0001 * index)
        jittered.append(labeled_row(**{**_as_kwargs(row), "features": features}))
    for family, sample in (("lightgbm", constant), ("xgboost", constant), ("catboost", jittered)):
        mean_pred = _fit_objective(sample, family, "mean")
        median_pred = _fit_objective(sample, family, "median")
        assert abs(mean_pred[0] - median_pred[0]) > 0.5


def test_game_context_columns_stay_line_free_and_change_the_fit() -> None:
    pooled = VariantSpec("pooled", "mean", "direct", False)
    context = VariantSpec("pooled", "mean", "direct", True)
    per_snapshot = VariantSpec("per_snapshot", "mean", "direct", False)
    assert feature_columns(pooled) == FEATURE_NAMES + ("snapshot_hours_before_tip",)
    assert feature_columns(per_snapshot) == FEATURE_NAMES
    assert feature_columns(context)[-3:] == (
        "game_context_available",
        "game_spread_home",
        "game_total_points",
    )
    assert_line_free(feature_columns(context))
    rows = []
    game_context = {}
    for index in range(8):
        spread = 0.0 if index < 4 else 10.0
        rows.append(
            labeled_row(
                game_id=index + 1,
                actual=spread,
                features=zero_features(0.0),
                components={"pts": spread},
                line=5.0,
            )
        )
        game_context[index + 1] = {"game_spread_home": spread, "game_total_points": 210.0}
    model = _fit(
        rows,
        variant=context,
        hyperparams={
            "n_estimators": 1,
            "max_depth": 1,
            "learning_rate": 1.0,
            "min_child_samples": 1,
            "num_leaves": 2,
            "random_state": 0,
        },
        game_context=game_context,
        version="ctx",
    )
    preds = model.predict(rows, game_context=game_context)
    assert abs(preds[0] - preds[-1]) > 5
    bare = model.predict(rows)
    assert all(math.isfinite(pred) for pred in bare)
    with pytest.raises(ValueError, match="line"):
        _fit(
            rows,
            variant=context,
            game_context={
                1: {"closing_line": 1.0, "game_spread_home": 0.0, "game_total_points": 1.0}
            },
            version="ctx-bad",
        )


def test_unknown_hyperparameter_is_rejected() -> None:
    rows = signal_rows()
    with pytest.raises(ValueError, match="hyperparam"):
        _fit(rows, hyperparams={**SMALL, "not_a_real_knob": 1}, version="bad-hp")
    with pytest.raises(ValueError, match="market"):
        _fit(rows, market="points", version="bad-market")


def _fit_objective(rows, family: str, objective: str) -> tuple[float, ...]:
    variant = VariantSpec("per_snapshot", objective, "direct", False)
    model = fit_model(
        rows,
        market="pts",
        family=family,
        variant=variant,
        hyperparams={
            "n_estimators": 1,
            "max_depth": 1,
            "learning_rate": 1.0,
            "min_child_samples": 1,
            "num_leaves": 2,
            "random_state": 0,
        },
        trained_through=date(2024, 4, 15),
        code_sha="grid",
        version=f"{family}-{objective}",
    )
    return model.predict(rows)


def _as_kwargs(row) -> dict[str, object]:
    return {
        "game_id": row.game_id,
        "player_id": row.player_id,
        "market": row.market,
        "snapshot_point": row.snapshot_point,
        "season": row.season,
        "game_date_et": row.game_date_et,
        "line": row.line,
        "actual": row.actual,
        "minutes": row.minutes,
        "features": dict(row.features),
        "component_features": {
            name: dict(values) for name, values in row.component_features.items()
        },
        "components": dict(row.components),
    }
