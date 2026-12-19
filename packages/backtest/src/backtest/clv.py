"""Closing line value for one combo.

The close is the latest available pre-tip median for the same game, player,
and market. Snapshot points run ``12h``, ``6h``, ``3h``, then ``1h``, so
``1h`` is the last snapshot when that line exists. If ``1h`` is missing, the
latest remaining pre-tip snapshot is the close. A missing close is left out
of the mean and counted.

For an over pick, CLV is ``close - pick``. For an under pick, CLV is
``pick - close``. A prediction equal to the line is not a pick.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from db.constants import SNAPSHOT_POINTS

from backtest.gate import label_side

# Closest to tip first. ``1h`` is the last snapshot.
_CLOSE_ORDER: tuple[str, ...] = tuple(reversed(SNAPSHOT_POINTS))


@dataclass(frozen=True, slots=True)
class ClvScore:
    """Mean CLV and the share of scored picks with CLV above zero."""

    n_clv: int
    n_missing_close: int
    mean_clv: float | None
    share_positive: float | None


def closing_line(lines_by_point: Mapping[str, float]) -> float | None:
    """Return the latest pre-tip line, preferring ``1h`` when it is present."""
    for point in _CLOSE_ORDER:
        if point in lines_by_point:
            return float(lines_by_point[point])
    return None


def clv_for_pick(side: str, *, pick_line: float, close_line: float) -> float:
    """Return signed CLV. Positive means the close moved in the pick's favor."""
    if side == "over":
        return float(close_line) - float(pick_line)
    if side == "under":
        return float(pick_line) - float(close_line)
    raise ValueError(f"side must be over or under, not {side}")


def score_clv(rows: Sequence[object]) -> ClvScore:
    """Score CLV on recommendations that have a closing line."""
    values: list[float] = []
    missing = 0
    for row in rows:
        side = label_side(float(row.prediction), float(row.line))
        if side is None:
            continue
        close = row.close_line
        if close is None:
            missing += 1
            continue
        values.append(clv_for_pick(side, pick_line=float(row.line), close_line=float(close)))
    if not values:
        return ClvScore(
            n_clv=0,
            n_missing_close=missing,
            mean_clv=None,
            share_positive=None,
        )
    mean_clv = sum(values) / len(values)
    share = sum(1.0 for value in values if value > 0) / len(values)
    return ClvScore(
        n_clv=len(values),
        n_missing_close=missing,
        mean_clv=float(mean_clv),
        share_positive=float(share),
    )
