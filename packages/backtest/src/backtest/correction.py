"""Learn how far to move off the bookmakers' probability.

Trees add to the log-odds of the price, so a prop they know nothing about
keeps the bookmakers' probability. Whole game dates are held out to choose how
many trees to keep, because the decision times of one prop share its result.
No tree is kept unless the trees beat the price on those dates by ``MIN_ERRORS``.

All markets share the trees. A number on the scale of the market's stat is
written in SDs of the market's misses, so a market with few props can borrow
from the others.

What the trees see can be swapped. ``current_inputs`` is every feature and the
model's prediction. ``with_price`` turns other columns into inputs.
With ``markets``, the trees learn from and move only those markets. The others
keep the probability of the price.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from itertools import compress

import lightgbm as lgb
import numpy as np
from db.constants import MARKETS
from features.contract import FEATURE_NAMES
from models.matrix import SNAPSHOT_HOURS

from backtest.edge import (
    PricedProp,
    PriceModel,
    clustered_mean,
    date_index,
    fit_price_only,
    line_gaps,
    price_logits,
    sigmoid,
)

Inputs = Callable[[Sequence[PricedProp], Mapping[str, float]], np.ndarray]

FOLDS = 5
TREE_COUNTS = range(5, 85, 5)
MIN_ERRORS = 2.0
SETTINGS: Mapping[str, object] = {
    "objective": "binary",
    "boost_from_average": False,
    "learning_rate": 0.1,
    "max_depth": 3,
    "num_leaves": 8,
    "min_data_in_leaf": 200,
    "lambda_l2": 50.0,
    "feature_fraction": 0.5,
    "deterministic": True,
    "force_row_wise": True,
    "num_threads": 1,
    "seed": 0,
    "verbosity": -1,
}
TYPICAL_RESULTS = tuple(
    name
    for name in FEATURE_NAMES
    if name.startswith("player_target_") and name != "player_target_std_10"
)
CURRENT_INPUT_NAMES = (*FEATURE_NAMES, "line", "gap", "price", "hours")


@dataclass(frozen=True, slots=True)
class Correction:
    """The price and the trees that move off it. ``trees`` is ``None`` when none helped."""

    price: PriceModel
    trees: lgb.Booster | None
    inputs: Inputs
    can_be_empty: np.ndarray
    markets: frozenset[str]

    @property
    def n_trees(self) -> int:
        return 0 if self.trees is None else self.trees.num_trees()

    def probability_over(self, props: Sequence[PricedProp]) -> np.ndarray:
        logits = self.price.logits_over(props)
        moved = np.array([prop.market in self.markets for prop in props], bool)
        if not moved.any():
            return sigmoid(logits)
        columns = self.inputs(list(compress(props, moved)), self.price.spreads)
        # LightGBM would read an empty value as 0 when the fit never saw one.
        surprises = np.flatnonzero(np.isnan(columns).any(axis=0) & ~self.can_be_empty)
        if len(surprises):
            raise ValueError(f"inputs that were never empty in the fit: {surprises.tolist()}")
        if self.trees is not None:
            logits[moved] += self.trees.predict(columns, raw_score=True)
        return sigmoid(logits)


def current_inputs(props: Sequence[PricedProp], spreads: Mapping[str, float]) -> np.ndarray:
    """Return every feature, the line, the model's gap to it, the price, and the hours."""
    columns = {
        name: np.array([prop.features[name] for prop in props], float) for name in FEATURE_NAMES
    }
    line = np.array([prop.line for prop in props])
    spread = _spread_of(props, spreads)
    for name in TYPICAL_RESULTS:
        columns[name] = (columns[name] - line) / spread
    columns["player_target_std_10"] = columns["player_target_std_10"] / spread
    return np.column_stack(
        [
            *columns.values(),
            line / spread,
            line_gaps(props, spreads),
            price_logits(props),
            _hours(props),
        ]
    )


def with_price(new: Inputs) -> Inputs:
    """Return ``new`` plus the line, the price, and the hours before tip.

    ``new`` gives one row per prop and marks an empty input with NaN. The
    model's prediction is not added.
    """

    def inputs(props: Sequence[PricedProp], spreads: Mapping[str, float]) -> np.ndarray:
        line = np.array([prop.line for prop in props]) / _spread_of(props, spreads)
        return np.column_stack([new(props, spreads), line, price_logits(props), _hours(props)])

    return inputs


def combine_inputs(parts: Sequence[Inputs], *, with_current: bool) -> Inputs:
    """Return the columns of every part together, with the line, the price, and the hours once.

    ``with_current`` adds everything in ``current_inputs``, which holds those three.
    """

    def new(props: Sequence[PricedProp], spreads: Mapping[str, float]) -> np.ndarray:
        return np.column_stack([part(props, spreads) for part in parts])

    def with_everything(props: Sequence[PricedProp], spreads: Mapping[str, float]) -> np.ndarray:
        return np.column_stack([current_inputs(props, spreads), new(props, spreads)])

    return with_everything if with_current else with_price(new)


def fit_correction(
    props: Sequence[PricedProp],
    *,
    inputs: Inputs = current_inputs,
    markets: Collection[str] = MARKETS,
    n_trees: int | None = None,
) -> Correction | None:
    """Fit on every decided prop. ``None`` when there are too few to fit the price.

    Held-out dates choose the number of trees unless ``n_trees`` gives it.
    """
    price = fit_price_only(props)
    if price is None:
        return None
    decided = [prop for prop in props if prop.winner is not None and prop.market in markets]
    columns = inputs(decided, price.spreads)
    won = np.array([prop.winner == "over" for prop in decided])
    start = price.logits_over(decided)
    if n_trees is None:
        n_trees = _trees_to_keep(columns, won, start, date_index(decided))
    trees = _grow(columns, won, start, n_trees) if n_trees else None
    return Correction(price, trees, inputs, np.isnan(columns).any(axis=0), frozenset(markets))


def _trees_to_keep(
    inputs: np.ndarray, won: np.ndarray, start: np.ndarray, dates: np.ndarray
) -> int:
    fold = dates % FOLDS
    if len(set(fold)) < FOLDS:
        return 0
    saved = np.empty((len(TREE_COUNTS), len(won)))
    for number in range(FOLDS):
        held_out = fold == number
        trees = _grow(inputs[~held_out], won[~held_out], start[~held_out], max(TREE_COUNTS))
        price_loss = _losses(start[held_out], won[held_out])
        for position, count in enumerate(TREE_COUNTS):
            added = trees.predict(inputs[held_out], raw_score=True, num_iteration=count)
            saved[position, held_out] = price_loss - _losses(start[held_out] + added, won[held_out])
    best = int(saved.mean(axis=1).argmax())
    gain = clustered_mean(zip(dates.tolist(), saved[best].tolist(), strict=True))
    if gain is None or gain.value <= MIN_ERRORS * gain.error:
        return 0
    return TREE_COUNTS[best]


def _grow(inputs: np.ndarray, won: np.ndarray, start: np.ndarray, n_trees: int) -> lgb.Booster:
    data = lgb.Dataset(inputs, label=won.astype(float), init_score=start)
    return lgb.train(dict(SETTINGS), data, num_boost_round=n_trees)


def _losses(logits: np.ndarray, won: np.ndarray) -> np.ndarray:
    return np.logaddexp(0.0, np.where(won, -logits, logits))


def _spread_of(props: Sequence[PricedProp], spreads: Mapping[str, float]) -> np.ndarray:
    return np.array([spreads.get(prop.market, np.inf) for prop in props])


def _hours(props: Sequence[PricedProp]) -> list[float]:
    return [SNAPSHOT_HOURS[prop.snapshot_point] for prop in props]
