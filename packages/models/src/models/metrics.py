"""Score a prediction against the realized total and the prop line.

``mae``, ``rmse``, and ``naive_mae`` use every row. ``naive_mae`` treats
``player_target_mean_10`` as the forecast. A row is a push, and is left out
of ``hit_rate``, when ``actual == line`` or ``prediction == line``. A hit is
a decided row where the prediction and the actual sit on the same side of
the line. ``edge`` is ``prediction - line`` and is not a model output.

``ci_low`` is a date-clustered bootstrap. Game dates are drawn with
replacement, 400 times, with NumPy's Generator at the given seed. The bound
is the nearest-rank 5th percentile. When fewer than 8 decided rows or fewer
than 2 dates are available, ``ci_low`` is ``0.0``. ``beat_breakeven`` is
true when ``hit_rate`` is above ``0.524``. ``beat_naive_mae`` is true when
``mae`` is strictly below ``naive_mae``.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

import numpy as np

from models.contract import BREAK_EVEN_HIT_RATE

BOOTSTRAP_REPLICATES = 400
BOOTSTRAP_PERCENTILE = 5.0
SMALL_SAMPLE = 8


def score_predictions(
    rows: Sequence[object],
    predictions: Sequence[float],
    *,
    seed: int = 0,
) -> dict[str, float | int | bool]:
    """Return mae, naive error, hit rate, and the clustered lower bound."""
    if len(rows) != len(predictions):
        raise ValueError("predictions must match the rows")
    if not rows:
        raise ValueError("metrics need at least one row")
    errors: list[float] = []
    naive_errors: list[float] = []
    clusters: dict[object, list[bool]] = {}
    for row, prediction in zip(rows, predictions, strict=True):
        pred = float(prediction)
        actual = float(row.actual)
        if not math.isfinite(pred) or not math.isfinite(actual):
            raise ValueError("predictions and actuals must be finite")
        errors.append(abs(pred - actual))
        naive = float(row.features["player_target_mean_10"])
        naive_errors.append(abs(naive - actual))
        if row.line is None:
            continue
        line = float(row.line)
        if not math.isfinite(line):
            raise ValueError("lines must be finite")
        if actual == line or pred == line:
            continue
        hit = (pred - line) * (actual - line) > 0
        clusters.setdefault(row.game_date_et, []).append(hit)
    mae = sum(errors) / len(errors)
    naive_mae = sum(naive_errors) / len(naive_errors)
    mean_square = sum(error * error for error in errors) / len(errors)
    decided = [hit for hits in clusters.values() for hit in hits]
    n_decided = len(decided)
    hit_rate = 0.0 if n_decided == 0 else sum(1.0 for hit in decided if hit) / n_decided
    return {
        "mae": float(mae),
        "naive_mae": float(naive_mae),
        "rmse": float(mean_square**0.5),
        "n": len(rows),
        "n_decided": n_decided,
        "hit_rate": float(hit_rate),
        "ci_low": float(_ci_low(clusters, seed)),
        "beat_naive_mae": bool(mae < naive_mae),
        "beat_breakeven": bool(hit_rate > BREAK_EVEN_HIT_RATE),
    }


def _ci_low(clusters: dict[object, list[bool]], seed: int) -> float:
    dates = sorted(clusters)
    decided = sum(len(clusters[day]) for day in dates)
    if decided == 0 or decided < SMALL_SAMPLE or len(dates) < 2:
        return 0.0
    rng = np.random.default_rng(seed)
    samples: list[float] = []
    for _ in range(BOOTSTRAP_REPLICATES):
        drawn = rng.choice(len(dates), size=len(dates), replace=True)
        hits: list[bool] = []
        for index in drawn:
            hits.extend(clusters[dates[int(index)]])
        samples.append(sum(1.0 for hit in hits if hit) / len(hits))
    return _nearest_rank(samples, BOOTSTRAP_PERCENTILE)


def _nearest_rank(samples: list[float], percentile: float) -> float:
    ordered = sorted(samples)
    rank = max(1, math.ceil(percentile / 100.0 * len(ordered)))
    return ordered[rank - 1]
