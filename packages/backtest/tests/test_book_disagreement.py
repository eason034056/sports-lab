"""How far the books are from each other at one line."""

from __future__ import annotations

import math
from dataclasses import replace

import numpy as np
import pytest
from backtest.book_disagreement import disagreement_inputs, disagreements
from db.median import VendorQuote
from quotes import EVEN, quote

KEY = (1, 101, "pts", "6h")
LEAN = (-150, 130)
LEAN_FAIR = (150 / 250) / (150 / 250 + 100 / 230)


def measured(*quotes: VendorQuote, line: float = 20.5) -> tuple[float, ...]:
    return disagreements({KEY: line}, {KEY: list(quotes)})[KEY]


def books(names: str, odds: tuple[int, int] = EVEN, line: float = 20.5) -> list[VendorQuote]:
    return [quote(name, line, *odds) for name in names.split()]


def test_the_spread_is_the_standard_deviation_and_every_book_counts() -> None:
    sd, n_books, _ = measured(*books("DraftKings A B"), *books("FanDuel", LEAN))
    assert sd == pytest.approx(np.std([0.5, 0.5, 0.5, LEAN_FAIR]))
    assert n_books == 4


def test_two_books_are_too_few() -> None:
    assert np.isnan(measured(*books("DraftKings FanDuel"))).all()


def test_only_two_sided_quotes_at_the_stored_line_count() -> None:
    noise = [*books("C", line=21.5), quote("D", 20.5, -110, None), quote("E", 20.5, None, -110)]
    assert np.isnan(measured(*books("A B"), *noise)).all()
    assert measured(*books("A B F"), *noise)[1] == 3


def test_draftkings_and_fanduel_are_compared_with_three_others() -> None:
    gap = measured(*books("DraftKings", LEAN), *books("FanDuel A B C"))[2]
    assert gap == pytest.approx((LEAN_FAIR + 0.5) / 2 - 0.5)


def test_one_of_the_two_is_enough() -> None:
    gap = measured(*books("FanDuel", LEAN), *books("A B C"))[2]
    assert gap == pytest.approx(LEAN_FAIR - 0.5)


def test_the_comparison_is_empty_with_two_others_or_without_the_two() -> None:
    sd, n_books, gap = measured(*books("DraftKings FanDuel A B"))
    assert (sd, n_books) == (0.0, 4) and math.isnan(gap)
    assert math.isnan(measured(*books("A B C D"))[2])


def test_a_line_without_quotes_is_empty() -> None:
    assert np.isnan(disagreements({KEY: 20.5}, {})[KEY]).all()


def test_the_inputs_follow_the_props() -> None:
    from test_correction import season

    prop = season(seed=1, props=1)[1]
    other = replace(prop, key=(99, 101, "pts", "6h"))
    columns = disagreement_inputs({prop.key: (0.02, 5.0, 0.01)})([other, prop], {})
    assert np.isnan(columns[0]).all()
    assert columns[1].tolist() == [0.02, 5.0, 0.01]
