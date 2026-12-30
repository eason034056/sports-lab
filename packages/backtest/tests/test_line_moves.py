"""How far the line and the probability moved before a decision time."""

from __future__ import annotations

import math
from dataclasses import replace

import numpy as np
import pytest
from backtest.line_moves import line_moves, move_inputs
from backtest.roi import QuoteKey
from db.median import VendorQuote
from quotes import EVEN, quote

LEAN = quote("DraftKings", 20.5, -150, 130)
LEAN_LOGIT = math.log((150 / 250) / (100 / 230))


def key(point: str, game: int = 1) -> QuoteKey:
    return (game, 101, "pts", point)


def moves(
    lines: dict[str, float], quotes: dict[str, list[VendorQuote]] | None = None
) -> dict[str, tuple[float, ...]]:
    priced = {point: [quote("DraftKings", line, *EVEN)] for point, line in lines.items()}
    found = line_moves(
        {key(point): line for point, line in lines.items()},
        {key(point): group for point, group in (priced | (quotes or {})).items()},
    )
    return {point: found[key(point)] for point in lines}


def test_the_line_is_compared_with_the_previous_and_the_first_decision_time() -> None:
    found = moves({"12h": 20.5, "6h": 22.5, "3h": 21.5, "1h": 21.5})
    assert [found[point][0] for point in ("6h", "3h", "1h")] == [2.0, -1.0, 0.0]
    assert [found[point][2] for point in ("6h", "3h", "1h")] == [2.0, 1.0, 1.0]


def test_the_probability_moves_in_log_odds() -> None:
    found = moves({"12h": 20.5, "6h": 20.5, "3h": 20.5}, {"6h": [LEAN]})
    assert found["6h"] == pytest.approx((0.0, LEAN_LOGIT, 0.0, LEAN_LOGIT))
    assert found["3h"] == pytest.approx((0.0, -LEAN_LOGIT, 0.0, 0.0))


def test_everything_is_empty_twelve_hours_before_tip() -> None:
    assert np.isnan(moves({"12h": 20.5, "6h": 21.5})["12h"]).all()


def test_a_missing_previous_time_is_empty_and_no_older_one_replaces_it() -> None:
    found = moves({"12h": 20.5, "3h": 22.5})["3h"]
    assert np.isnan(found[:2]).all()
    assert found[2] == 2.0


def test_a_missing_first_time_is_empty() -> None:
    found = moves({"6h": 20.5, "3h": 22.5})["3h"]
    assert found[0] == 2.0
    assert np.isnan(found[2:]).all()


def test_a_line_without_a_two_sided_price_has_no_probability_to_compare() -> None:
    one_sided = quote("DraftKings", 20.5, -110, None)
    found = moves({"12h": 20.5, "6h": 21.5}, {"12h": [one_sided]})["6h"]
    assert (found[0], found[2]) == (1.0, 1.0)
    assert math.isnan(found[1]) and math.isnan(found[3])


def test_a_later_time_changes_nothing() -> None:
    early = moves({"12h": 20.5, "6h": 21.5})
    assert moves({"12h": 20.5, "6h": 21.5, "3h": 30.5, "1h": 9.5})["6h"] == early["6h"]


def test_the_inputs_count_lines_in_sds_and_leave_probabilities_alone() -> None:
    from test_correction import season

    prop = season(seed=1, props=1)[1]
    other = replace(prop, key=(99, 101, "pts", "6h"))
    columns = move_inputs({prop.key: (2.0, 0.3, 4.0, 0.5)})([prop, other], {"pts": 4.0})
    assert columns[0].tolist() == [0.5, 0.3, 1.0, 0.5]
    assert np.isnan(columns[1]).all()
