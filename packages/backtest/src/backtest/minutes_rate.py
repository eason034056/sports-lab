"""E3: predict minutes and output per minute, then multiply.

Minutes are easier to predict than shooting, and an absence changes them most.
The product replaces the prediction of the current model.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import replace

from models.contract import LabeledRow
from models.model import TrainedModel

Fit = Callable[[Sequence[LabeledRow], Sequence[float] | None], TrainedModel]


def predict_minutes_times_rate(
    past: Sequence[LabeledRow], upcoming: Sequence[LabeledRow], *, fit: Fit
) -> list[float]:
    """Return one prediction per upcoming row.

    ``fit`` trains a model of ``actual`` with the given weights. The rate model
    is weighted by the minutes played, so a short game counts for little.
    """
    minutes = fit([replace(row, actual=row.minutes) for row in past], None).predict(upcoming)
    rate = fit(
        [replace(row, actual=row.actual / row.minutes) for row in past],
        [row.minutes for row in past],
    ).predict(upcoming)
    return [played * output for played, output in zip(minutes, rate, strict=True)]
