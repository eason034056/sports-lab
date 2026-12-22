"""Evaluation metrics: pushes, naive error, and the date-clustered lower bound."""

from __future__ import annotations

from models import score_predictions
from rows import labeled_row, zero_features


def _row(game_id: int, *, actual: float, line: float, mean_10: float) -> object:
    return labeled_row(
        game_id=game_id,
        actual=actual,
        line=line,
        features=zero_features(mean_10),
        components={"pts": actual},
    )


def test_mae_uses_every_row_and_hit_rate_skips_pushes() -> None:
    rows = (
        _row(1, actual=12.0, line=10.0, mean_10=11.0),
        _row(2, actual=10.0, line=10.0, mean_10=10.0),
    )
    metrics = score_predictions(rows, (11.0, 10.0))
    assert metrics["n"] == 2
    assert metrics["n_decided"] == 1
    assert metrics["hit_rate"] == 1.0
    assert metrics["mae"] == 0.5
    assert metrics["naive_mae"] == 0.5
    assert metrics["rmse"] == (0.5) ** 0.5
    assert metrics["ci_low"] == 0.0
    assert metrics["beat_naive_mae"] is False
    assert metrics["beat_breakeven"] is True


def test_ci_low_is_zero_for_small_samples_and_one_when_every_cluster_hits() -> None:
    small = tuple(_row(index, actual=12.0, line=10.0, mean_10=11.0) for index in range(1, 4))
    small_metrics = score_predictions(small, tuple(11.0 for _ in small))
    assert small_metrics["n_decided"] == 3
    assert small_metrics["hit_rate"] == 1.0
    assert small_metrics["ci_low"] == 0.0

    large = tuple(_row(index, actual=12.0, line=10.0, mean_10=11.0) for index in range(1, 11))
    preds = tuple(11.0 for _ in large)
    once = score_predictions(large, preds, seed=0)
    twice = score_predictions(large, preds, seed=0)
    assert once == twice
    assert once["ci_low"] == 1.0
    assert once["beat_breakeven"] is True

    misses = tuple(_row(index, actual=8.0, line=10.0, mean_10=9.0) for index in range(1, 11))
    missed = score_predictions(misses, tuple(11.0 for _ in misses))
    assert missed["hit_rate"] == 0.0
    assert missed["ci_low"] == 0.0
    assert missed["beat_breakeven"] is False
