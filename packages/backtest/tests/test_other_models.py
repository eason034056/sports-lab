"""The methods that are not LightGBM, on made-up numbers."""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest
from backtest.other_models import (
    _forward,
    _slopes,
    fit_catboost,
    fit_linear,
    fit_network,
)
from backtest.player_model import METHODS, MODELS

FITS = {"linear": fit_linear, "network": fit_network, "catboost": fit_catboost}


def made_up(seed: int, *, n: int = 6000) -> tuple[np.ndarray, np.ndarray]:
    """A stat that is minutes times rate, a column of large numbers, and one that is constant."""
    rng = np.random.default_rng(seed)
    inputs = np.column_stack(
        [rng.uniform(5, 40, n), rng.uniform(0, 1, n), rng.normal(5000, 900, n), np.full(n, 3.0)]
    )
    return inputs, inputs[:, 0] * inputs[:, 1]


def share_explained(found: np.ndarray, truth: np.ndarray) -> float:
    return 1 - float(np.mean((found - truth) ** 2) / np.var(truth))


@pytest.mark.parametrize("name", FITS)
def test_every_method_learns_and_repeats(name: str) -> None:
    inputs, truth = made_up(0)
    target = truth + np.random.default_rng(1).normal(0, 4, len(truth))
    new, new_truth = made_up(2)
    first, second = (FITS[name](inputs, target).predict(new) for _ in range(2))
    assert np.array_equal(first, second)
    assert share_explained(first, new_truth) > 0.8
    assert first.mean() == pytest.approx(new_truth.mean(), abs=0.5)


def test_the_network_finds_a_product_that_a_line_cannot() -> None:
    inputs, truth = made_up(0)
    new, new_truth = made_up(2)
    line, network = (fit(inputs, truth).predict(new) for fit in (fit_linear, fit_network))
    assert share_explained(line, new_truth) < 0.95 < share_explained(network, new_truth)


@pytest.mark.parametrize("name", FITS)
def test_an_empty_value_counts_as_an_average_one(name: str) -> None:
    inputs, target = made_up(0)
    inputs[::10, 0] = np.nan
    model = FITS[name](inputs, target)
    new = np.array([[np.nan, 0.5, 5000.0, 3.0], [22.5, 0.5, 5000.0, 3.0]])
    empty, average = model.predict(new)
    assert np.isfinite(empty)
    if name != "catboost":  # CatBoost has its own way, as LightGBM has.
        assert empty == pytest.approx(average, abs=0.3)


@pytest.mark.parametrize("name", ["linear", "network"])
def test_a_value_far_outside_the_fit_is_cut(name: str) -> None:
    inputs, target = made_up(0)
    model = FITS[name](inputs, target)
    far = np.array([[22.0, 0.5, 1e5, 3.0], [22.0, 0.5, 1e9, 999.0]])
    first, second = model.predict(far)
    assert first == pytest.approx(second)


def test_the_line_gives_the_weight_of_a_plain_line() -> None:
    inputs = np.linspace(0, 10, 200_000)[:, None]
    model = fit_linear(inputs, 2 * inputs[:, 0] + 1)
    # The pull toward zero is as strong as 1,000 rows.
    assert np.diff(model.predict(np.array([[2.0], [3.0]])))[0] == pytest.approx(2 / 1.005)


def test_every_slope_of_the_network_is_right() -> None:
    rng = np.random.default_rng(0)
    layers = [rng.normal(size=size) for size in ((3, 5), 5, (5, 4), 4, (4, 1), 1)]
    inputs, target = rng.normal(size=(40, 3)), rng.normal(size=(40, 1))

    def loss() -> float:
        return float(np.mean((_forward(layers, inputs)[-1] - target) ** 2) / 2)

    for layer, slopes in zip(layers, _slopes(layers, inputs, target), strict=True):
        for place in np.ndindex(layer.shape):
            kept = layer[place]
            layer[place] = kept + 1e-6
            more = loss()
            layer[place] = kept - 1e-6
            less = loss()
            layer[place] = kept
            assert slopes[place] == pytest.approx((more - less) / 2e-6, abs=1e-7)


def test_every_name_is_fitted_by_its_own_method() -> None:
    assert {name: METHODS[method] for name, method in _methods().items()} == {
        "history_linear": fit_linear,
        "history_network": fit_network,
        "history_catboost": fit_catboost,
    }
    plain = MODELS["history"]
    for name, method in _methods().items():
        assert replace(MODELS[name], method="trees") == plain, method


def _methods() -> dict[str, str]:
    return {name: model.method for name, model in MODELS.items() if model.method != "trees"}
