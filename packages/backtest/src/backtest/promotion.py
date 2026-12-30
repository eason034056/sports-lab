"""Decide whether a trained model may replace the live one of its market.

Both are judged by their return on the holdout season, at the prices books
posted. The return must not be below the live model's. It need not be a
profit, because no model has one yet and a market needs some live model.

Returns are compared at the four decimals that are stored and printed. Two
models of one market are scored on the same bets when the season and the
number of priced bets agree.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from backtest.roi import RoiScore


@dataclass(frozen=True, slots=True)
class HoldoutReturn:
    """How one model did on the priced bets of its market in the holdout season."""

    season: str
    bets: int
    roi: float
    gates_passed: int


def pool_return(season: str, gates: Iterable[tuple[RoiScore, bool]]) -> HoldoutReturn | None:
    """Pool one market's gates, each with its pass flag. ``None`` without a priced bet."""
    scored = list(gates)
    priced = [(score.roi, score.n_bets) for score, _ in scored if score.roi is not None]
    bets = sum(count for _, count in priced)
    if not bets:
        return None
    return HoldoutReturn(
        season=season,
        bets=bets,
        roi=round(sum(roi * count for roi, count in priced) / bets, 4),
        gates_passed=sum(passed for _, passed in scored),
    )


def objection(candidate: HoldoutReturn | None, live: HoldoutReturn | None) -> str | None:
    """Return why ``candidate`` may not replace the ``live`` model, or ``None`` if it may."""
    if candidate is None:
        return "it has no return on the holdout season"
    if live is None:
        return "the live version has no return on the holdout season"
    if (candidate.season, candidate.bets) != (live.season, live.bets):
        return "the two were not scored on the same bets"
    if candidate.roi < live.roi:
        return f"its return {candidate.roi:+.4f} is below the live {live.roi:+.4f}"
    return None
