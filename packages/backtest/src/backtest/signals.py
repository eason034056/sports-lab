"""Terms on top of the price, each with one weight for all markets.

The current model is the price plus one term: the gap between its prediction and
the line in SDs. The terms here can replace the gap or stand next to it.

* ``chance`` turns the prediction into P(over the line) with a count
  distribution, because half a block is not half a normal SD.
* ``early_gap`` is the gap 12 and 6 hours before tip, and 0 later.
* ``past_misses`` is how far a player ended above his own lines in the last
  games.
* ``recent_bias`` is how much more often overs won than the posted price said, in
  the last month, in this market and in all markets.

The last two read results only up to two days before the game. The night before
could still be playing 12 hours before an early tip. A fitted weight of
``recent_bias`` is too low, because the price of the market in the same fit holds the
same results. Only a lead on held-out dates counts.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta

import numpy as np

from backtest.edge import (
    MIN_PROPS,
    PricedProp,
    PriceModel,
    date_index,
    fit_logistic,
    fit_price_only,
    line_gaps,
    price_logits,
    sigmoid,
)
from backtest.roi import QuoteKey

KNOWN_AFTER_DAYS = 2
MISS_GAMES = 20
MISS_PULL = 5
BIAS_DAYS = 30
BIAS_PULL = 500
EARLY = ("12h", "6h")


@dataclass(frozen=True, slots=True)
class Scales:
    """What a term needs from the fit: the SD of the misses and the extra spread of the counts."""

    spreads: Mapping[str, float]
    extra: Mapping[str, float]


Term = Callable[[Sequence[PricedProp], Scales], np.ndarray]


@dataclass(frozen=True, slots=True)
class TermModel:
    """The price with fitted terms on top."""

    price: PriceModel
    scales: Scales
    terms: Mapping[str, Term]
    weights: Mapping[str, float]

    def probability_over(self, props: Sequence[PricedProp]) -> np.ndarray:
        logits = self.price.logits_over(props)
        for name, term in self.terms.items():
            logits = logits + self.weights[name] * term(props, self.scales)
        return sigmoid(logits)


def fit_terms(props: Sequence[PricedProp], terms: Mapping[str, Term]) -> TermModel | None:
    """Fit the price of every market and one weight per term together."""
    decided = [prop for prop in props if prop.winner is not None]
    price_only = fit_price_only(props)
    if price_only is None or len(decided) < MIN_PROPS:
        return None
    markets = sorted({prop.market for prop in decided})
    scales = Scales(
        price_only.spreads,
        {m: _extra_spread([prop for prop in decided if prop.market == m]) for m in markets},
    )
    price = price_logits(decided)
    member = np.array([[prop.market == market for market in markets] for prop in decided], float)
    columns = [term(decided, scales)[:, None] for term in terms.values()]
    design = np.hstack([member, member * price[:, None], *columns])
    won = np.array([prop.winner == "over" for prop in decided], float)
    # The prices are pulled toward the posted ones. A term is not, because the pull would
    # depend on its unit. The tiny value only keeps a term that is always 0 solvable.
    pull = np.r_[np.ones(2 * len(markets)), np.full(len(terms), 1e-9)]
    fitted, _ = fit_logistic(design, won, price, pull, date_index(decided))
    n = len(markets)
    return TermModel(
        price=PriceModel(
            spreads=price_only.spreads,
            price_terms={
                market: (float(fitted[i]), float(fitted[n + i])) for i, market in enumerate(markets)
            },
            weight=None,
        ),
        scales=scales,
        terms=dict(terms),
        weights={name: float(fitted[2 * n + i]) for i, name in enumerate(terms)},
    )


def gap(props: Sequence[PricedProp], scales: Scales) -> np.ndarray:
    return line_gaps(props, scales.spreads)


def early_gap(props: Sequence[PricedProp], scales: Scales) -> np.ndarray:
    return gap(props, scales) * np.array([prop.snapshot_point in EARLY for prop in props])


def chance(props: Sequence[PricedProp], scales: Scales) -> np.ndarray:
    """Return the log-odds of the over from a negative binomial around the prediction.

    A market without props in the fit gets 0, as its gap does.
    """
    mean = np.maximum([prop.prediction for prop in props], 0.05)
    line = np.array([prop.line for prop in props])
    shape = 1 / np.array([scales.extra.get(prop.market, 1.0) for prop in props])
    below, equal = np.zeros(len(props)), np.zeros(len(props))
    ratio = mean / (mean + shape)
    now = np.exp(shape * np.log(shape / (mean + shape)))
    for count in range(int(line.max()) + 1):
        below += np.where(count < line, now, 0.0)
        equal += np.where(count == line, now, 0.0)
        now = now * (count + shape) / (count + 1) * ratio
    over = np.clip((1 - below - equal) / (1 - equal), 0.01, 0.99)
    known = np.array([prop.market in scales.extra for prop in props])
    return np.where(known, np.log(over / (1 - over)), 0.0)


def lookup(values: Mapping[QuoteKey, float], *, in_spreads: bool = False) -> Term:
    """Return a term that reads one stored value per prop."""

    def term(props: Sequence[PricedProp], scales: Scales) -> np.ndarray:
        found = np.array([values[prop.key] for prop in props])
        if in_spreads:
            found = found / np.array([scales.spreads.get(prop.market, np.inf) for prop in props])
        return found

    return term


def past_misses(props: Sequence[PricedProp]) -> dict[QuoteKey, float]:
    """Return the mean result minus line of the player's last games, pulled toward 0."""
    found: dict[QuoteKey, float] = {}
    for key, known in _known_misses(props):
        last = known[-MISS_GAMES:]
        found[key] = sum(last) / (len(last) + MISS_PULL)
    return found


def known_games(props: Sequence[PricedProp]) -> dict[QuoteKey, int]:
    """Return how many earlier games ``past_misses`` can choose from."""
    return {key: len(known) for key, known in _known_misses(props)}


def _known_misses(props: Sequence[PricedProp]) -> Iterator[tuple[QuoteKey, list[float]]]:
    """Yield the result minus line of each game that was surely over, oldest first."""
    groups: dict[tuple, dict] = defaultdict(dict)
    for prop in props:
        # Times come in any order. The last line before tip has the fewest hours.
        game, player, market, point = prop.key
        games = groups[prop.season, player, market]
        hours = int(point.removesuffix("h"))
        if game not in games or hours < games[game][0]:
            games[game] = (hours, prop.game_date_et, prop.actual - prop.line)
    ordered = {
        name: sorted((day, miss) for _, day, miss in games.values())
        for name, games in groups.items()
    }
    for prop in props:
        _, player, market, _ = prop.key
        until = prop.game_date_et - timedelta(days=KNOWN_AFTER_DAYS)
        yield (
            prop.key,
            [miss for day, miss in ordered[prop.season, player, market] if day <= until],
        )


def recent_bias(props: Sequence[PricedProp], *, by_market: bool) -> dict[QuoteKey, float]:
    """Return how much more often overs won lately than the posted price said."""
    totals: dict[tuple, list[float]] = defaultdict(lambda: [0.0, 0.0])
    for prop in props:
        if prop.winner is not None:
            total = totals[prop.season, prop.market if by_market else "", prop.game_date_et]
            total[0] += (prop.winner == "over") - prop.fair_over
            total[1] += 1
    cache: dict[tuple, float] = {}
    found: dict[QuoteKey, float] = {}
    for prop in props:
        name = (prop.season, prop.market if by_market else "", prop.game_date_et)
        if name not in cache:
            days = range(KNOWN_AFTER_DAYS, KNOWN_AFTER_DAYS + BIAS_DAYS)
            past = [
                totals[key]
                for day in days
                if (key := (*name[:2], prop.game_date_et - timedelta(days=day))) in totals
            ]
            cache[name] = sum(p[0] for p in past) / (sum(p[1] for p in past) + BIAS_PULL)
        found[prop.key] = cache[name]
    return found


def _extra_spread(props: Sequence[PricedProp]) -> float:
    """Return a in ``variance = mean + a * mean**2``, from the misses of one market."""
    mean = np.maximum([prop.prediction for prop in props], 0.05)
    miss = np.array([prop.actual for prop in props]) - mean
    return float(max((miss**2 - mean).sum() / (mean**2).sum(), 1e-3))
