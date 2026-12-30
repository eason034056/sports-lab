"""Betting on the one book that is behind the others."""

from __future__ import annotations

import math
import random
from datetime import date, timedelta

import numpy as np
import pytest
from backtest.price_comparison import best_bets, book_offers, fit_price_comparison, result_spread
from db.median import VendorQuote
from quotes import EVEN, quote
from rows import labeled_row

KEY = (1, 101, "pts", "6h")


def prop(game: int = 1, *, actual: float = 25.0, point: str = "6h", day: int = 0):
    return labeled_row(
        game_id=game,
        market="pts",
        snapshot_point=point,
        actual=actual,
        game_date_et=date(2023, 11, 1) + timedelta(days=day),
    )


def offers(*quotes: VendorQuote, line: float = 20.5, spread: float = 4.0, actual: float = 25.0):
    return book_offers([prop(actual=actual)], {KEY: line}, {KEY: list(quotes)}, spread=spread)


def books(names: str, odds: tuple[int, int] = EVEN, line: float = 20.5) -> list[VendorQuote]:
    return [quote(name, line, *odds) for name in names.split()]


def test_the_probability_comes_from_the_other_books_at_the_stored_line() -> None:
    found = offers(*books("A B C"), *books("D", (-150, 130)))
    fair = (150 / 250) / (150 / 250 + 100 / 230)
    with_d = (0.5 + 0.5 + fair) / 3
    expected = [math.log(with_d / (1 - with_d))] * 3 + [0.0]
    assert found.others.tolist() == pytest.approx(expected)


def test_a_book_needs_three_others() -> None:
    assert len(offers(*books("A B C")).line) == 0
    assert len(offers(*books("A B C D")).line) == 4
    assert offers(*books("A B C"), *books("D", line=21.5)).line.tolist() == [21.5]


def test_a_line_far_from_the_median_is_ignored() -> None:
    found = offers(*books("A B C"), *books("D", line=22.5), *books("E", line=23.0))
    assert found.line.tolist() == [22.5]
    assert found.shift.tolist() == [-0.5]


def test_a_book_that_adds_up_to_less_than_one_is_ignored_everywhere() -> None:
    free = books("D", (110, 110))
    assert len(offers(*books("A B"), *free, *books("E")).line) == 0
    assert len(offers(*books("A B C"), *free).line) == 0
    assert len(offers(*books("A B C"), *books("D", (100, 100))).line) == 4


def test_a_one_sided_quote_is_ignored() -> None:
    assert len(offers(*books("A B C"), quote("D", 20.5, 200, None)).line) == 0


def test_a_second_line_of_the_same_book_is_not_another_book() -> None:
    assert len(offers(*books("A B"), *books("B D", line=21.5)).line) == 0


def test_every_prop_has_the_same_total_weight() -> None:
    rows = [prop(1), prop(2)]
    lines = {(1, 101, "pts", "6h"): 20.5, (2, 101, "pts", "6h"): 20.5}
    quotes = dict(zip(lines, (books("A B C D"), books("A B C D E F")), strict=True))
    found = book_offers(rows, lines, quotes, spread=4.0)
    assert np.bincount(found.prop, found.weight).tolist() == pytest.approx([1.0, 1.0])
    assert found.weight.tolist() == pytest.approx([1 / 4] * 4 + [1 / 6] * 6)


def test_a_prop_with_more_books_does_not_teach_more() -> None:
    rows, lines, quotes = [], {}, {}
    for game in range(1_000):
        few = game % 2 == 0
        rows.append(prop(game, actual=25.0 if few else 15.0, day=game % 150))
        key = (game, 101, "pts", "6h")
        lines[key] = 20.5
        quotes[key] = books("A B C D" if few else "A B C D E F G H")
    model = fit_price_comparison(book_offers(rows, lines, quotes, spread=4.0))
    assert model.intercept == pytest.approx(0.0, abs=1e-6)


def test_the_spread_is_that_of_the_result_minus_the_line() -> None:
    rows = [prop(1, actual=24.5), prop(2, actual=18.5), prop(3, actual=99.0)]
    lines = {(1, 101, "pts", "6h"): 20.5, (2, 101, "pts", "6h"): 20.5}
    assert result_spread(rows, lines) == pytest.approx(3.0)


def slow_book_season(seed: int, *, lag: float, props: int = 3_000):
    """Four books agree on a fair coin. The fifth keeps a line that is ``lag`` too low."""
    rng = random.Random(seed)
    rows, lines, quotes = [], {}, {}
    for game in range(props):
        late = game % 2 == 0
        actual = 20.5 + rng.gauss(0.0, 4.0)
        rows.append(prop(game, actual=round(actual), day=game % 150))
        key = (game, 101, "pts", "6h")
        lines[key] = 20.5
        quotes[key] = books("A B C D") + books("Slow", line=20.5 - (lag if late else 0.0))
    return rows, lines, quotes


def test_it_bets_on_the_book_that_is_behind_and_wins() -> None:
    fit_rows, fit_lines, fit_quotes = slow_book_season(1, lag=1.5)
    spread = result_spread(fit_rows, fit_lines)
    model = fit_price_comparison(book_offers(fit_rows, fit_lines, fit_quotes, spread=spread))
    assert model.line_value > 0.8
    assert abs(model.intercept) < 0.15
    rows, lines, quotes = slow_book_season(2, lag=1.5)
    bets = best_bets(model, book_offers(rows, lines, quotes, spread=spread))
    late = {row.game_id for row in rows if row.game_id % 2 == 0}
    assert len(bets) == pytest.approx(len(late), rel=0.05)
    assert np.mean([profit for _, profit in bets]) > 0.1


def test_it_does_not_bet_when_no_book_is_behind() -> None:
    data = slow_book_season(3, lag=0.0)
    spread = result_spread(data[0], data[1])
    found = book_offers(*data, spread=spread)
    model = fit_price_comparison(found)
    assert best_bets(model, found) == []


def test_a_prop_gets_one_bet_on_the_highest_expected_return() -> None:
    model = fit_price_comparison(book_offers(*slow_book_season(4, lag=1.5), spread=4.0))
    found = offers(
        *books("A B C D"), *books("Near", (120, -140)), *books("Best", (150, -180)), actual=25.0
    )
    assert best_bets(model, found) == [(date(2023, 11, 1), pytest.approx(1.5))]


def test_the_bet_is_settled_at_the_line_of_that_book() -> None:
    model = fit_price_comparison(book_offers(*slow_book_season(4, lag=1.5), spread=4.0))
    quotes = [*books("A B C D"), *books("Slow", line=19.0)]
    for actual, profit in ((20.0, 100 / 110), (19.0, 0.0), (18.0, -1.0)):
        ((_, won),) = best_bets(model, offers(*quotes, actual=actual))
        assert won == pytest.approx(profit)


def test_results_do_not_change_which_bets_are_made() -> None:
    model = fit_price_comparison(book_offers(*slow_book_season(4, lag=1.5), spread=4.0))
    rows, lines, quotes = slow_book_season(5, lag=1.5, props=300)
    other = slow_book_season(6, lag=1.5, props=300)[0]
    first = best_bets(model, book_offers(rows, lines, quotes, spread=4.0))
    second = best_bets(model, book_offers(other, lines, quotes, spread=4.0))
    assert [day for day, _ in first] == [day for day, _ in second]


def test_the_result_does_not_choose_between_two_good_quotes() -> None:
    model = fit_price_comparison(book_offers(*slow_book_season(4, lag=1.5), spread=4.0))
    quotes = [*books("A B C D"), *books("High", (150, -180)), *books("Low", (-180, 150))]
    ((_, over_won),) = best_bets(model, offers(*quotes, actual=25.0))
    ((_, under_won),) = best_bets(model, offers(*quotes, actual=15.0))
    # One side pays 1.5 and the other loses the stake. The bet stays on the same side.
    assert sorted([over_won, under_won]) == pytest.approx([-1.0, 1.5])


def test_too_few_props_give_no_model() -> None:
    assert (
        fit_price_comparison(book_offers(*slow_book_season(7, lag=1.0, props=400), spread=4.0))
        is None
    )
