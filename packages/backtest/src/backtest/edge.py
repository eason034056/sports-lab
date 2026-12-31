"""Measure what the model knows that the price does not.

A bet needs a better probability than the price, not a better stat forecast.
The test fits ``logit P(over)`` on the price alone and on the price plus the
model's gap, which is the prediction minus the line in SDs of the market's
misses. ``weight`` is what one SD of gap adds. Each market has its own
intercept and price slope, so a price that favors one side in every game is
not credited to the model.

Errors are clustered by game date, because the decision times of one prop and
the props of one night share their outcomes. A push returns the stake. It
counts in a return and is left out of a probability.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from functools import cache
from types import MappingProxyType
from typing import Protocol

import numpy as np
from db.constants import MARKETS, SNAPSHOT_POINTS
from db.median import VendorQuote, american_implied_probability
from models.contract import LabeledRow

from backtest.gate import label_side
from backtest.roi import Payout, QuoteKey, best_payout, mean_payout

MIN_PROPS = 500
NEW_ABSENCE_MINUTES = 20.0


@dataclass(frozen=True, slots=True)
class Estimate:
    """A mean or a weight, its date-clustered standard error, and the props behind it."""

    value: float
    error: float
    n: int


@dataclass(frozen=True, slots=True)
class PricedProp:
    """One prop at one decision time that the model takes a side on and a book prices."""

    key: QuoteKey
    market: str
    snapshot_point: str
    season: str
    game_date_et: Hashable
    line: float
    actual: float
    prediction: float
    fair_over: float
    mean: Payout
    best: Payout
    clean_injury_clock: bool
    new_minutes_out: float
    features: Mapping[str, float]

    @property
    def side(self) -> str:
        return "over" if self.prediction > self.line else "under"

    @property
    def winner(self) -> str | None:
        return label_side(self.actual, self.line)

    def payout(self, price: str) -> Payout:
        return self.best if price == "best" else self.mean

    def profit(self, side: str, *, price: str) -> float:
        if side == "favorite":
            return self.payout(price).favorite_profit(actual=self.actual, line=self.line)
        chosen = self.side if side == "model" else side
        return self.payout(price).profit(chosen, actual=self.actual, line=self.line)


@dataclass(frozen=True, slots=True)
class PricedProps:
    """The props that can be scored, and how many had a side but no price."""

    props: tuple[PricedProp, ...]
    n_unpriced: int


class OverModel(Protocol):
    """Anything that turns priced props into P(over)."""

    def probability_over(self, props: Sequence[PricedProp]) -> np.ndarray: ...


class KnownOver:
    """Probabilities worked out once, so that every group of props reads the same ones."""

    def __init__(self, props: Sequence[PricedProp], over: np.ndarray) -> None:
        self._over = dict(zip((prop.key for prop in props), over.tolist(), strict=True))

    def probability_over(self, props: Sequence[PricedProp]) -> np.ndarray:
        return np.array([self._over[prop.key] for prop in props])


@dataclass(frozen=True, slots=True)
class PriceModel:
    """Fitted terms on top of the price. ``weight`` is ``None`` when the gap was left out."""

    spreads: Mapping[str, float]
    price_terms: Mapping[str, tuple[float, float]]
    weight: Estimate | None

    def probability_over(self, props: Sequence[PricedProp]) -> np.ndarray:
        return sigmoid(self.logits_over(props))

    def logits_over(self, props: Sequence[PricedProp]) -> np.ndarray:
        price = price_logits(props)
        terms = np.array([self.price_terms.get(prop.market, (0.0, 0.0)) for prop in props])
        logits = price + terms[:, 0] + terms[:, 1] * price
        if self.weight is not None:
            logits = logits + self.weight.value * line_gaps(props, self.spreads)
        return logits


@dataclass(frozen=True, slots=True)
class HoldoutScore:
    """How a fit on one season does on the next.

    ``gain`` is the log loss per prop that the model saves over the price
    alone. ``bets`` is the return of the sides it expects to profit on at the
    best price. ``price_only_bets`` is the same rule without the model.
    """

    gain: Estimate
    bets: Estimate | None
    price_only_bets: Estimate | None


REGIONS: Mapping[str, Callable[[PricedProp], bool]] = MappingProxyType(
    {
        "all": lambda prop: True,
        **{name: lambda prop, name=name: prop.market == name for name in MARKETS},
        **{name: lambda prop, name=name: prop.snapshot_point == name for name in SNAPSHOT_POINTS},
        "clean_injury_clock": lambda prop: prop.clean_injury_clock,
        "new_absence": lambda prop: (
            prop.clean_injury_clock and prop.new_minutes_out >= NEW_ABSENCE_MINUTES
        ),
    }
)


def price_props(
    rows: Sequence[LabeledRow],
    predictions: Sequence[float],
    lines: Mapping[QuoteKey, float],
    quotes: Mapping[QuoteKey, Sequence[VendorQuote]],
    *,
    newly_out: Mapping[QuoteKey, float],
) -> PricedProps:
    """Join each prediction to its line and prices. ``lines`` must hold every row."""
    props: list[PricedProp] = []
    n_unpriced = 0
    for row, prediction in zip(rows, predictions, strict=True):
        key = prop_key(row)
        line = lines[key]
        if label_side(prediction, line) is None:
            continue
        mean = mean_payout(quotes.get(key, ()), line)
        best = best_payout(quotes.get(key, ()), line)
        if mean is None or best is None:
            n_unpriced += 1
            continue
        props.append(
            PricedProp(
                key=key,
                market=row.market,
                snapshot_point=row.snapshot_point,
                season=row.season,
                game_date_et=row.game_date_et,
                line=line,
                actual=row.actual,
                prediction=float(prediction),
                fair_over=fair_over(quotes[key], line),
                mean=mean,
                best=best,
                clean_injury_clock=_clean_injury_clock(row),
                new_minutes_out=newly_out.get(key, 0.0),
                features=row.features,
            )
        )
    return PricedProps(tuple(props), n_unpriced)


def newly_out_minutes(rows: Iterable[LabeledRow]) -> dict[QuoteKey, float]:
    """Return the teammate minutes ruled out since the decision time before each row."""
    by_prop: dict[tuple[int, int, str], dict[str, LabeledRow]] = {}
    for row in rows:
        by_prop.setdefault((row.game_id, row.player_id, row.market), {})[row.snapshot_point] = row
    found: dict[QuoteKey, float] = {}
    for by_point in by_prop.values():
        earlier: float | None = None
        for point in SNAPSHOT_POINTS:
            row = by_point.get(point)
            if row is None:
                continue
            now = minutes_out(row)
            known = earlier is not None and now is not None
            found[prop_key(row)] = max(0.0, now - earlier) if known else 0.0
            earlier = now
    return found


def prop_key(row: LabeledRow) -> QuoteKey:
    return (row.game_id, row.player_id, row.market, row.snapshot_point)


def side_returns(props: Sequence[PricedProp], *, price: str) -> dict[str, Estimate | None]:
    """Return the profit per unit of the model and of three bets that need no model."""
    return {
        side: clustered_mean((prop.game_date_et, prop.profit(side, price=price)) for prop in props)
        for side in ("model", "over", "under", "favorite")
    }


def lead_over(props: Sequence[PricedProp], side: str, *, price: str) -> Estimate | None:
    """Return the model's profit minus the profit of always betting ``side``."""
    return clustered_mean(
        (prop.game_date_et, prop.profit("model", price=price) - prop.profit(side, price=price))
        for prop in props
    )


def fit_price_model(props: Sequence[PricedProp], *, with_gap: bool = True) -> PriceModel | None:
    """Fit P(over) from the price and the gap. ``None`` below ``MIN_PROPS`` decided props."""
    decided = [prop for prop in props if prop.winner is not None]
    if len(decided) < MIN_PROPS:
        return None
    markets = sorted({prop.market for prop in decided})
    spreads = {
        market: _rms([prop.actual - prop.prediction for prop in decided if prop.market == market])
        for market in markets
    }
    price = price_logits(decided)
    member = np.array([[prop.market == market for market in markets] for prop in decided], float)
    columns = [member, member * price[:, None]]
    # A weak pull toward the posted price keeps a market with few props solvable.
    pull = [1.0] * (2 * len(markets))
    if with_gap:
        columns.append(line_gaps(decided, spreads)[:, None])
        pull.append(0.0)
    design = np.hstack(columns)
    won = np.array([prop.winner == "over" for prop in decided], float)
    terms, covariance = fit_logistic(design, won, price, np.array(pull), date_index(decided))
    n_markets = len(markets)
    return PriceModel(
        spreads=spreads,
        price_terms={
            market: (float(terms[index]), float(terms[n_markets + index]))
            for index, market in enumerate(markets)
        },
        weight=(
            Estimate(float(terms[-1]), math.sqrt(covariance[-1, -1]), len(decided))
            if with_gap
            else None
        ),
    )


def fit_price_only(props: Sequence[PricedProp]) -> PriceModel | None:
    """Fit P(over) from the price alone, which is what every other model has to beat."""
    return fit_price_model(props, with_gap=False)


def score_holdout(
    fit_props: Sequence[PricedProp],
    test_props: Sequence[PricedProp],
    *,
    fit: Callable[[Sequence[PricedProp]], OverModel | None] = fit_price_model,
) -> HoldoutScore | None:
    """Fit on one season and score the next against the price alone."""
    model, price_only = fit(fit_props), fit_price_only(fit_props)
    if model is None or price_only is None:
        return None
    return score_model(model, price_only, test_props)


def score_model(
    model: OverModel, price_only: OverModel, props: Sequence[PricedProp]
) -> HoldoutScore | None:
    """Score two fitted models on props that neither has seen."""
    gain = gain_over(model, price_only, props)
    if gain is None:
        return None
    return HoldoutScore(gain, _bets(model, props), _bets(price_only, props))


def gain_over(new: OverModel, old: OverModel, props: Sequence[PricedProp]) -> Estimate | None:
    """Return the log loss per decided prop that ``new`` saves over ``old``."""
    decided = [prop for prop in props if prop.winner is not None]
    if not decided:
        return None
    saved = _log_loss(old, decided) - _log_loss(new, decided)
    return clustered_mean(
        (prop.game_date_et, float(value)) for prop, value in zip(decided, saved, strict=True)
    )


def clustered_mean(pairs: Iterable[tuple[Hashable, float]]) -> Estimate | None:
    """Average the values with an error that treats each date as one draw."""
    totals: dict[Hashable, list[float]] = {}
    for day, value in pairs:
        total = totals.setdefault(day, [0.0, 0.0])
        total[0] += value
        total[1] += 1
    n_days = len(totals)
    if n_days < 2:
        return None
    n = sum(count for _, count in totals.values())
    mean = sum(value for value, _ in totals.values()) / n
    spread = sum((value - mean * count) ** 2 for value, count in totals.values())
    return Estimate(mean, math.sqrt(spread * n_days / (n_days - 1)) / n, int(n))


def _bets(model: OverModel, props: Sequence[PricedProp]) -> Estimate | None:
    taken: list[tuple[Hashable, float]] = []
    for prop, over in zip(props, model.probability_over(props), strict=True):
        expected = {
            "over": over * (1 + prop.best.over) - 1,
            "under": (1 - over) * (1 + prop.best.under) - 1,
        }
        side = max(expected, key=expected.__getitem__)
        if expected[side] > 0:
            taken.append((prop.game_date_et, prop.profit(side, price="best")))
    return clustered_mean(taken)


def _log_loss(model: OverModel, props: Sequence[PricedProp]) -> np.ndarray:
    over = model.probability_over(props)
    won = np.array([prop.winner == "over" for prop in props])
    return -np.log(np.where(won, over, 1 - over))


def fit_logistic(
    design: np.ndarray,
    won: np.ndarray,
    offset: np.ndarray,
    pull: np.ndarray,
    dates: np.ndarray,
    weights: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Fit log-odds added to ``offset``. Return the terms and their date-clustered covariance."""
    weights = np.ones(len(won)) if weights is None else weights
    terms = np.zeros(design.shape[1])
    for _ in range(50):
        chance = sigmoid(offset + design @ terms)
        curvature = (design * (weights * chance * (1 - chance))[:, None]).T @ design + np.diag(pull)
        step = np.linalg.solve(curvature, design.T @ (weights * (won - chance)) - pull * terms)
        terms += step
        if np.abs(step).max() < 1e-9:
            break
    else:
        raise ValueError("the price model did not converge")
    chance = sigmoid(offset + design @ terms)
    by_date = np.zeros((dates.max() + 1, design.shape[1]))
    np.add.at(by_date, dates, design * (weights * (won - chance))[:, None])
    n_days = len(by_date)
    inverse = np.linalg.inv(curvature)
    return terms, inverse @ (by_date.T @ by_date) @ inverse * n_days / max(1, n_days - 1)


def date_index(props: Sequence[PricedProp]) -> np.ndarray:
    positions: dict[Hashable, int] = {}
    return np.array([positions.setdefault(prop.game_date_et, len(positions)) for prop in props])


def price_logits(props: Sequence[PricedProp]) -> np.ndarray:
    fair = np.array([prop.fair_over for prop in props])
    return np.log(fair / (1 - fair))


def line_gaps(props: Sequence[PricedProp], spreads: Mapping[str, float]) -> np.ndarray:
    return np.array(
        [(prop.prediction - prop.line) / spreads.get(prop.market, math.inf) for prop in props]
    )


def sigmoid(logits: np.ndarray) -> np.ndarray:
    return 1 / (1 + np.exp(-logits))


def _rms(misses: Sequence[float]) -> float:
    return math.sqrt(sum(miss * miss for miss in misses) / len(misses))


def fair_over(quotes: Sequence[VendorQuote], line: float) -> float | None:
    """Average P(over) of the books that price both sides at ``line``, without their margin."""
    shares = [share for _, share in fair_shares(quotes, line)]
    return sum(shares) / len(shares) if shares else None


def fair_shares(quotes: Sequence[VendorQuote], line: float) -> list[tuple[str, float]]:
    """Return each book that prices both sides at ``line`` with its own P(over)."""
    return [
        (quote.vendor, _share(quote.over_odds, quote.under_odds))
        for quote in quotes
        if float(quote.line) == line
        and quote.over_odds is not None
        and quote.under_odds is not None
    ]


@cache
def _share(over_odds: int, under_odds: int) -> float:
    over = american_implied_probability(over_odds)
    under = american_implied_probability(under_odds)
    return float(over / (over + under))


def minutes_out(row: LabeledRow) -> float | None:
    """Return the teammate minutes ruled out, or ``None`` without an injury report."""
    if not row.features["injury_report_available"]:
        return None
    return float(row.features["team_missing_min_out"])


def _clean_injury_clock(row: LabeledRow) -> bool:
    # Until 2025-12-22 the league named each hourly report 30 minutes before the time printed in
    # it, and we store the name. In data from before feature version 3, a cutoff in the first half
    # of an hour can read a later report. In newer data this only splits the props by the minute.
    return row.as_of.minute >= 30
