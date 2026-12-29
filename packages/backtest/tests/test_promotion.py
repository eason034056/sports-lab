"""When a trained model may replace the live one of its market."""

from __future__ import annotations

from dataclasses import replace

import pytest
from backtest.promotion import HoldoutReturn, objection, pool_return
from backtest.roi import RoiScore

LIVE = HoldoutReturn(season="2025-26", bets=800, roi=-0.0437, gates_passed=1)


def _gate(bets: int, roi: float | None) -> RoiScore:
    return RoiScore(n_bets=bets, n_unpriced=0, roi=roi, ci_low=None, favorite_roi=roi)


def test_every_bet_counts_the_same_in_the_pooled_return() -> None:
    gates = [(_gate(100, 0.10), True), (_gate(300, -0.10), False), (_gate(0, None), True)]

    assert pool_return("2025-26", gates) == HoldoutReturn(
        season="2025-26", bets=400, roi=-0.05, gates_passed=2
    )


def test_a_market_without_one_priced_bet_has_no_return() -> None:
    assert pool_return("2025-26", [(_gate(0, None), True)]) is None
    assert pool_return("2025-26", []) is None


@pytest.mark.parametrize("roi", [-0.0437, -0.0436, 0.02])
def test_a_return_that_is_not_below_the_live_one_is_enough(roi: float) -> None:
    assert objection(replace(LIVE, roi=roi, gates_passed=0), LIVE) is None


@pytest.mark.parametrize(
    ("candidate", "live", "why"),
    [
        (replace(LIVE, roi=-0.0438), LIVE, "its return -0.0438 is below the live -0.0437"),
        (None, LIVE, "it has no return"),
        (LIVE, None, "the live version has no return"),
        (replace(LIVE, roi=0.5, bets=799), LIVE, "not scored on the same bets"),
        (replace(LIVE, roi=0.5, season="2026-27"), LIVE, "not scored on the same bets"),
    ],
)
def test_a_lower_or_unproven_return_is_an_objection(
    candidate: HoldoutReturn | None, live: HoldoutReturn | None, why: str
) -> None:
    assert why in str(objection(candidate, live))
