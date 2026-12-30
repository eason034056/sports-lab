"""Predicted minutes times predicted output per minute."""

from __future__ import annotations

from collections.abc import Sequence

import pytest
from backtest.minutes_rate import predict_minutes_times_rate
from models.contract import LabeledRow
from rows import labeled_row, zero_features


class MeanModel:
    """Predicts the weighted mean of what it was fitted on, plus the row's rest days."""

    def __init__(self, rows: Sequence[LabeledRow], weights: Sequence[float] | None) -> None:
        weights = [1.0] * len(rows) if weights is None else weights
        total = sum(row.actual * weight for row, weight in zip(rows, weights, strict=True))
        self.mean = total / sum(weights)

    def predict(self, rows: Sequence[LabeledRow]) -> tuple[float, ...]:
        return tuple(self.mean + row.features["rest_days"] for row in rows)


def row(game_id: int, *, actual: float, minutes: float, rest: float = 0.0) -> LabeledRow:
    return labeled_row(
        game_id=game_id,
        actual=actual,
        minutes=minutes,
        features=zero_features() | {"rest_days": rest},
    )


def test_minutes_and_rate_are_multiplied() -> None:
    past = [row(1, actual=30.0, minutes=40.0), row(2, actual=5.0, minutes=10.0)]
    upcoming = [row(3, actual=0.0, minutes=1.0), row(4, actual=0.0, minutes=1.0, rest=1.0)]
    minutes, rate = 25.0, 35.0 / 50.0
    assert predict_minutes_times_rate(past, upcoming, fit=MeanModel) == pytest.approx(
        [minutes * rate, (minutes + 1) * (rate + 1)]
    )


def test_the_rate_is_weighted_by_minutes_and_the_minutes_are_not() -> None:
    seen: list[tuple[list[float], list[float] | None]] = []

    def fit(rows: Sequence[LabeledRow], weights: Sequence[float] | None) -> MeanModel:
        seen.append(([r.actual for r in rows], None if weights is None else list(weights)))
        return MeanModel(rows, weights)

    past = [row(1, actual=30.0, minutes=40.0), row(2, actual=5.0, minutes=10.0)]
    predict_minutes_times_rate(past, past, fit=fit)
    assert seen == [([40.0, 10.0], None), ([0.75, 0.5], [40.0, 10.0])]


def test_the_result_of_the_game_to_predict_is_not_used() -> None:
    past = [row(1, actual=30.0, minutes=40.0)]
    first = predict_minutes_times_rate(past, [row(2, actual=1.0, minutes=2.0)], fit=MeanModel)
    other = predict_minutes_times_rate(past, [row(2, actual=50.0, minutes=48.0)], fit=MeanModel)
    assert first == other
