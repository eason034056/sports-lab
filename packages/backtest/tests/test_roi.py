"""Return per unit staked: prices, pushes, the favorite baseline, and the bound."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from backtest.gate import GATE_CI_THRESHOLD, score_combo
from backtest.roi import QuoteKey, score_roi
from backtest.rows import ScoredRow
from db.median import VendorQuote
from helpers import scored_row

LINE = 1.5
OVER_WINS = 2.0
UNDER_WINS = 1.0


def quote(
    over: int | None, under: int | None, *, line: float = LINE, vendor: str = "DraftKings"
) -> VendorQuote:
    return VendorQuote(
        vendor=vendor,
        line=Decimal(str(line)),
        over_odds=over,
        under_odds=under,
        bdl_overlap=True,
    )


def bet(
    game_id: int,
    *,
    pick: str = "over",
    actual: float = OVER_WINS,
    game_date_et: date | None = None,
) -> ScoredRow:
    prediction = {"over": LINE + 0.4, "under": LINE - 0.4, "none": LINE}[pick]
    return scored_row(
        game_id=game_id,
        market="stl",
        line=LINE,
        actual=actual,
        prediction=prediction,
        game_date_et=game_date_et,
    )


def season(*, wins: int, losses: int) -> list[ScoredRow]:
    """Over picks on distinct dates."""
    outcomes = [OVER_WINS] * wins + [UNDER_WINS] * losses
    return [bet(game_id, actual=actual) for game_id, actual in enumerate(outcomes, start=1)]


def quoted(rows: list[ScoredRow], *quotes: VendorQuote) -> dict[QuoteKey, list[VendorQuote]]:
    """Give every row the same quotes."""
    return {
        (row.game_id, row.player_id, row.market, row.snapshot_point): list(quotes) for row in rows
    }


def test_sixty_percent_at_minus_180_loses_money_while_the_hit_rate_beats_the_gate() -> None:
    rows = season(wins=60, losses=40)
    score = score_roi(rows, quoted(rows, quote(-180, 150)))
    assert score.n_bets == 100
    assert score.roi == pytest.approx((60 * 100 / 180 - 40) / 100)
    assert score.roi < 0
    assert score_combo(rows).hit_rate > GATE_CI_THRESHOLD


def test_minus_180_breaks_even_at_nine_wins_in_fourteen() -> None:
    rows = season(wins=9, losses=5)
    assert score_roi(rows, quoted(rows, quote(-180, 150))).roi == pytest.approx(0.0)


def test_forty_five_percent_at_plus_150_makes_money() -> None:
    rows = season(wins=45, losses=55)
    assert score_roi(rows, quoted(rows, quote(150, -180))).roi == pytest.approx(0.125)


def test_an_under_pick_is_paid_at_the_under_price() -> None:
    rows = [bet(1, pick="under", actual=UNDER_WINS)]
    assert score_roi(rows, quoted(rows, quote(-180, 150))).roi == pytest.approx(1.5)


def test_a_push_returns_the_stake_and_still_counts_as_a_bet() -> None:
    rows = [bet(1), bet(2, actual=LINE)]
    score = score_roi(rows, quoted(rows, quote(100, -120)))
    assert score.n_bets == 2
    assert score.roi == pytest.approx(0.5)


def test_favorite_baseline_takes_the_shorter_price_on_the_same_bets() -> None:
    rows = [
        bet(1, pick="under", actual=OVER_WINS),
        bet(2, pick="under", actual=UNDER_WINS),
    ]
    score = score_roi(rows, quoted(rows, quote(-200, 170)))
    assert score.roi == pytest.approx((-1 + 1.7) / 2)
    assert score.favorite_roi == pytest.approx((0.5 - 1) / 2)


def test_a_model_that_only_picks_favorites_matches_the_baseline() -> None:
    rows = season(wins=7, losses=4)
    score = score_roi(rows, quoted(rows, quote(-200, 170)))
    assert score.roi == score.favorite_roi


def test_favorite_baseline_splits_the_stake_when_neither_side_is_favored() -> None:
    rows = season(wins=5, losses=0)
    score = score_roi(rows, quoted(rows, quote(-110, -110)))
    assert score.roi == pytest.approx(100 / 110)
    assert score.favorite_roi == pytest.approx((100 / 110 - 1) / 2)


def test_payout_is_the_average_of_books_on_our_line() -> None:
    rows = [bet(1)]
    quotes = quoted(
        rows,
        quote(100, -120, vendor="DraftKings"),
        quote(-200, 170, vendor="FanDuel"),
        quote(400, -600, vendor="Caesars", line=LINE + 1),
    )
    assert score_roi(rows, quotes).roi == pytest.approx((1.0 + 0.5) / 2)


@pytest.mark.parametrize(
    "unusable",
    [
        [],
        [quote(-180, 150, line=LINE + 1)],
        [quote(-180, None)],
        [quote(None, 150)],
    ],
    ids=["no books", "another line", "over only", "under only"],
)
def test_a_pick_without_a_two_sided_price_on_our_line_is_counted_not_scored(
    unusable: list[VendorQuote],
) -> None:
    priced, unpriced = bet(1), bet(2, actual=UNDER_WINS)
    quotes = quoted([priced], quote(100, -120)) | quoted([unpriced], *unusable)
    score = score_roi([priced, unpriced], quotes)
    assert (score.n_bets, score.n_unpriced) == (1, 1)
    assert score.roi == pytest.approx(1.0)


def test_a_pick_missing_from_the_quotes_is_unpriced() -> None:
    score = score_roi([bet(1)], {})
    assert (score.n_bets, score.n_unpriced) == (0, 1)
    assert score.roi is None
    assert score.ci_low is None
    assert score.favorite_roi is None


def test_a_prediction_equal_to_the_line_is_not_a_bet() -> None:
    rows = [bet(1, pick="none")]
    score = score_roi(rows, quoted(rows, quote(-110, -110)))
    assert (score.n_bets, score.n_unpriced) == (0, 0)


def test_lower_bound_resamples_whole_dates() -> None:
    good, bad = date(2025, 11, 1), date(2025, 11, 2)
    rows = [bet(n, game_date_et=good) for n in range(1, 11)]
    rows += [bet(n, actual=UNDER_WINS, game_date_et=bad) for n in range(11, 21)]
    score = score_roi(rows, quoted(rows, quote(100, -120)))
    assert score.roi == pytest.approx(0.0)
    assert score.ci_low == -1.0


def test_lower_bound_sits_below_the_roi_and_repeats_for_a_seed() -> None:
    rows = season(wins=60, losses=40)
    quotes = quoted(rows, quote(100, -120))
    score = score_roi(rows, quotes, seed=3)
    assert -1.0 < score.ci_low < score.roi
    assert score_roi(rows, quotes, seed=3) == score


@pytest.mark.parametrize(
    "rows",
    [
        season(wins=7, losses=0),
        [bet(n, game_date_et=date(2025, 11, 1)) for n in range(1, 21)],
    ],
    ids=["seven bets", "one date"],
)
def test_lower_bound_is_missing_when_the_sample_is_too_small(rows: list[ScoredRow]) -> None:
    score = score_roi(rows, quoted(rows, quote(100, -120)))
    assert score.roi == pytest.approx(1.0)
    assert score.ci_low is None
