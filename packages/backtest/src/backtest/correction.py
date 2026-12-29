"""Learn how far to move off the bookmakers' probability.

Trees add to the log-odds of the price, so a prop they know nothing about
keeps the bookmakers' probability. Whole game dates are held out to choose how
many trees to keep, because the decision times of one prop share its result.
No tree is kept unless the trees beat the price on those dates by ``MIN_ERRORS``.

All markets share the trees. A number on the scale of the market's stat is
written in SDs of the market's misses, so a market with few props can borrow
from the others.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import lightgbm as lgb
import numpy as np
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


@dataclass(frozen=True, slots=True)
class Correction:
    """The price and the trees that move off it. ``trees`` is ``None`` when none helped."""

    price: PriceModel
    trees: lgb.Booster | None

    @property
    def n_trees(self) -> int:
        return 0 if self.trees is None else self.trees.num_trees()

    def probability_over(self, props: Sequence[PricedProp]) -> np.ndarray:
        logits = self.price.logits_over(props)
        if self.trees is not None:
            inputs = _inputs(props, self.price.spreads)
            logits = logits + self.trees.predict(inputs, raw_score=True)
        return sigmoid(logits)


def fit_correction(props: Sequence[PricedProp]) -> Correction | None:
    """Fit on every decided prop. ``None`` when there are too few to fit the price."""
    price = fit_price_only(props)
    if price is None:
        return None
    decided = [prop for prop in props if prop.winner is not None]
    inputs = _inputs(decided, price.spreads)
    won = np.array([prop.winner == "over" for prop in decided])
    start = price.logits_over(decided)
    n_trees = _trees_to_keep(inputs, won, start, date_index(decided))
    return Correction(price, _grow(inputs, won, start, n_trees) if n_trees else None)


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


def _inputs(props: Sequence[PricedProp], spreads: Mapping[str, float]) -> np.ndarray:
    columns = {
        name: np.array([prop.features[name] for prop in props], float) for name in FEATURE_NAMES
    }
    line = np.array([prop.line for prop in props])
    spread = np.array([spreads.get(prop.market, np.inf) for prop in props])
    for name in TYPICAL_RESULTS:
        columns[name] = (columns[name] - line) / spread
    columns["player_target_std_10"] = columns["player_target_std_10"] / spread
    return np.column_stack(
        [
            *columns.values(),
            line / spread,
            line_gaps(props, spreads),
            price_logits(props),
            [SNAPSHOT_HOURS[prop.snapshot_point] for prop in props],
        ]
    )
