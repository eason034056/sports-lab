"""Small rolling reductions used by the feature builder.

Means are ``sum(window) / len(window)`` over the trailing window. An empty
window is 0. The EWMA uses span smoothing: ``alpha = 2 / (span + 1)``, the
first observation is the level, and each later game is
``alpha * value + (1 - alpha) * level``. The standard deviation is the
sample deviation (divide by ``n - 1``) and is 0 when fewer than two games
are in the window.
"""

from __future__ import annotations

import math


def mean(values: list[float], window: int | None = None) -> float:
    """Return the mean of the trailing window, or 0 when it is empty."""
    tail = values if window is None else values[-window:]
    if not tail:
        return 0.0
    return sum(tail) / len(tail)


def ewma(values: list[float], span: int) -> float:
    """Return the span EWMA of the whole series, or 0 when it is empty."""
    if not values:
        return 0.0
    alpha = 2.0 / (span + 1.0)
    level = values[0]
    for value in values[1:]:
        level = alpha * value + (1.0 - alpha) * level
    return level


def sample_std(values: list[float], window: int) -> float:
    """Return the sample standard deviation of the trailing window."""
    tail = values[-window:]
    count = len(tail)
    if count < 2:
        return 0.0
    center = sum(tail) / count
    variance = sum((value - center) ** 2 for value in tail) / (count - 1)
    return math.sqrt(variance)
