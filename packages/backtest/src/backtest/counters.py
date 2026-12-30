"""Take out the counts of past games, which never start again.

``player_games_played``, ``team_games_played``, and ``opp_games_played`` count
every game since the first stored season. Most of a new season therefore lies
above every value that the fit has seen, and a tree puts all of it in the leaf
of the last weeks it learned from.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace

import numpy as np
from features.contract import FEATURE_NAMES, FeatureMap
from models.contract import LabeledRow

from backtest.correction import CURRENT_INPUT_NAMES, current_inputs
from backtest.edge import PricedProp

COUNTERS = ("player_games_played", "team_games_played", "opp_games_played")
GAMES_PER_SEASON = 82
_COLUMNS = [CURRENT_INPUT_NAMES.index(name) for name in COUNTERS]


def without_counters(rows: Sequence[LabeledRow]) -> list[LabeledRow]:
    """Return the rows with every counter at 0, for a player model."""
    return [
        replace(
            row,
            features=_blank(row.features),
            component_features={
                market: _blank(features) for market, features in row.component_features.items()
            },
        )
        for row in rows
    ]


def inputs_without_counters(
    props: Sequence[PricedProp], spreads: Mapping[str, float]
) -> np.ndarray:
    """Return every current input with the counters at 0, for the shared trees."""
    columns = current_inputs(props, spreads)
    columns[:, _COLUMNS] = 0.0
    return columns


def one_season_later(props: Sequence[PricedProp]) -> list[PricedProp]:
    """Return the same props with counters as they would be one season later."""
    return [
        replace(
            prop,
            features={
                **prop.features,
                **{name: prop.features[name] + GAMES_PER_SEASON for name in COUNTERS},
            },
        )
        for prop in props
    ]


def _blank(features: Mapping[str, float]) -> FeatureMap:
    return FeatureMap([0.0 if name in COUNTERS else features[name] for name in FEATURE_NAMES])
