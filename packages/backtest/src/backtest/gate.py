"""Score one market and snapshot point, then apply the go-live gate.

A recommendation is a row whose prediction is strictly above or below the
median line. A prediction equal to the line cannot be labeled over or under,
so it is left out of the recommendation count and tallied in
``n_equal_line``. ``n`` is the recommendation count, including pushes.

A push is a recommendation whose actual equals the line. Pushes stay out of
the hit-rate numerator and denominator, and they stay in MAE. Gate MAE and
naive MAE use recommendations only. ``ci_low`` is the date-clustered
bootstrap from ``models.metrics.score_predictions``. There is no Holm or
other multiple-comparison correction. A combo passes only when ``n >= 500``,
``ci_low > 0.524``, and ``mae`` is strictly below ``naive_mae``.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from db.constants import MARKETS, SNAPSHOT_POINTS
from models.contract import BREAK_EVEN_HIT_RATE
from models.metrics import score_predictions

MIN_RECOMMENDATIONS = 500
GATE_CI_THRESHOLD = BREAK_EVEN_HIT_RATE


@dataclass(frozen=True, slots=True)
class ComboScore:
    """Hit rate, error, and counts for one market and snapshot point."""

    market: str
    snapshot_point: str
    n: int
    n_decided: int
    n_push: int
    n_equal_line: int
    hit_rate: float | None
    ci_low: float
    mae: float | None
    naive_mae: float | None


class _MetricRow:
    """Adapter so ``score_predictions`` can read a scored row."""

    def __init__(self, row: object) -> None:
        self.actual = row.actual
        self.line = row.line
        self.game_date_et = row.game_date_et
        self.features = {"player_target_mean_10": row.naive}


def gate_combos() -> tuple[tuple[str, str], ...]:
    """Return the 40 ``(market, snapshot_point)`` pairs in schema order."""
    return tuple((market, point) for market in MARKETS for point in SNAPSHOT_POINTS)


def label_side(prediction: float, line: float) -> str | None:
    """Return ``over``, ``under``, or ``None`` when the prediction equals the line."""
    if prediction > line:
        return "over"
    if prediction < line:
        return "under"
    return None


def combo_passed(score: ComboScore) -> bool:
    """True only when sample size, uncorrected CI, and MAE all clear the gate."""
    if score.n < MIN_RECOMMENDATIONS:
        return False
    if score.ci_low <= GATE_CI_THRESHOLD:
        return False
    if score.mae is None or score.naive_mae is None:
        return False
    return score.mae < score.naive_mae


def score_combo(rows: Sequence[object], *, seed: int = 0) -> ComboScore:
    """Score one combo. Empty input fails with ``n = 0`` and a null hit rate."""
    market = rows[0].market if rows else ""
    snapshot_point = rows[0].snapshot_point if rows else ""
    if not rows:
        return ComboScore(
            market=market,
            snapshot_point=snapshot_point,
            n=0,
            n_decided=0,
            n_push=0,
            n_equal_line=0,
            hit_rate=None,
            ci_low=0.0,
            mae=None,
            naive_mae=None,
        )
    n_equal_line = 0
    n_push = 0
    recommendations: list[object] = []
    for row in rows:
        side = label_side(float(row.prediction), float(row.line))
        if side is None:
            n_equal_line += 1
            continue
        recommendations.append(row)
        if float(row.actual) == float(row.line):
            n_push += 1
    metrics = score_predictions(
        [_MetricRow(row) for row in rows],
        [float(row.prediction) for row in rows],
        seed=seed,
    )
    n_decided = int(metrics["n_decided"])
    hit_rate = None if n_decided == 0 else float(metrics["hit_rate"])
    mae, naive_mae = _recommendation_mae(recommendations)
    return ComboScore(
        market=str(market),
        snapshot_point=str(snapshot_point),
        n=len(recommendations),
        n_decided=n_decided,
        n_push=n_push,
        n_equal_line=n_equal_line,
        hit_rate=hit_rate,
        ci_low=float(metrics["ci_low"]),
        mae=mae,
        naive_mae=naive_mae,
    )


def _recommendation_mae(rows: Sequence[object]) -> tuple[float | None, float | None]:
    if not rows:
        return None, None
    errors = [abs(float(row.prediction) - float(row.actual)) for row in rows]
    naive_errors = [abs(float(row.naive) - float(row.actual)) for row in rows]
    return sum(errors) / len(errors), sum(naive_errors) / len(naive_errors)
