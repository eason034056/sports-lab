"""Stronger predictions of what a player will do, to test against the current ones.

The current player model has 40 small trees on averages of the last 5 and 10 games
and of the season. Every model here has more and deeper trees, and some also see a long history.

The history weighs the games of a player by their age, over all seasons. It uses
only games at least two days earlier, because the night before may still be
playing 12 hours before an early tip.

No model here sees ``COUNTERS``. They count from the first stored season and never
start again, so most of a new season lies above every value in the fit. The
number of games in the history stops at one season for the same reason.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta

import lightgbm as lgb
import numpy as np
from models.contract import LabeledRow, VariantSpec
from models.matrix import design_matrix, feature_columns

from backtest.edge import prop_key

KNOWN_AFTER_DAYS = 2
HALF_LIVES = (15, 40, 120)
HISTORY_NAMES = (
    *(f"{kind}_{games}" for games in HALF_LIVES for kind in ("minutes", "output", "rate")),
    "games",
)
COUNTERS = ("player_games_played", "team_games_played", "opp_games_played")
MOST_GAMES = 82
# Every feature and the hours before tip, as in the current model.
BASE = VariantSpec("pooled", "mean", "direct", False)
# Chosen once and not tuned. A leaf needs 200 rows, which is about 50 games.
SETTINGS = {
    "objective": "regression",
    "learning_rate": 0.03,
    "num_leaves": 31,
    "max_depth": 6,
    "min_child_samples": 200,
    "feature_fraction": 0.5,
    "bagging_fraction": 0.5,
    "bagging_freq": 1,
    "seed": 0,
    "deterministic": True,
    "force_row_wise": True,
    "verbosity": -1,
}
TREES = 400


@dataclass(frozen=True, slots=True)
class PlayerModel:
    """Which inputs a model sees, and whether it multiplies minutes by output per minute."""

    history: bool
    by_minute: bool


MODELS: Mapping[str, PlayerModel] = {
    "more_trees": PlayerModel(history=False, by_minute=False),
    "history": PlayerModel(history=True, by_minute=False),
    "history_by_minute": PlayerModel(history=True, by_minute=True),
}


def predict_players(
    season: str,
    rows: Sequence[LabeledRow],
    upcoming: Sequence[LabeledRow],
    *,
    names: Sequence[str] = tuple(MODELS),
) -> dict[str, np.ndarray]:
    """Return the prediction of each named model for ``upcoming``, a part of ``rows``.

    The models are fitted on the seasons before ``season``. The history of an
    upcoming row also holds the earlier games of its own season.
    """
    place = {prop_key(row): number for number, row in enumerate(rows)}
    past = np.array([number for number, row in enumerate(rows) if row.season < season])
    ahead = np.array([place[prop_key(row)] for row in upcoming])
    base = design_matrix(rows, BASE, lambda row: row.features, None)
    base[:, [feature_columns(BASE).index(name) for name in COUNTERS]] = 0.0
    whole = np.hstack([base, long_history(rows)])
    actual = np.array([row.actual for row in rows])
    minutes = np.array([row.minutes for row in rows])
    found: dict[str, np.ndarray] = {}
    for name in names:
        model = MODELS[name]
        inputs = whole if model.history else base
        if model.by_minute:
            played = _fit(inputs[past], minutes[past]).predict(inputs[ahead])
            rate = _fit(inputs[past], actual[past] / minutes[past], weight=minutes[past]).predict(
                inputs[ahead]
            )
            found[name] = played * rate
        else:
            found[name] = _fit(inputs[past], actual[past]).predict(inputs[ahead])
    return found


def long_history(rows: Sequence[LabeledRow]) -> np.ndarray:
    """Return the columns ``HISTORY_NAMES`` for each row. A player without games has none."""
    games: dict[tuple[int, str], dict[int, tuple]] = defaultdict(dict)
    for row in rows:
        games[row.player_id, row.market][row.game_id] = (
            row.game_date_et,
            row.game_id,
            row.minutes,
            row.actual,
        )
    decays = 0.5 ** (1 / np.array(HALF_LIVES, float))
    columns = np.full((len(rows), len(HISTORY_NAMES)), np.nan)
    wanted: dict[tuple[int, str], list[int]] = defaultdict(list)
    for number, row in enumerate(rows):
        wanted[row.player_id, row.market].append(number)
    for player, numbers in wanted.items():
        ordered = sorted(games[player].values())
        numbers.sort(key=lambda number: rows[number].game_date_et)
        weight, minutes, output = np.zeros(3), np.zeros(3), np.zeros(3)
        known = 0
        for number in numbers:
            until = rows[number].game_date_et - timedelta(days=KNOWN_AFTER_DAYS)
            while known < len(ordered) and ordered[known][0] <= until:
                weight = weight * decays + 1
                minutes = minutes * decays + ordered[known][2]
                output = output * decays + ordered[known][3]
                known += 1
            if known:
                columns[number, :-1] = np.column_stack(
                    [minutes / weight, output / weight, output / minutes]
                ).ravel()
            columns[number, -1] = min(known, MOST_GAMES)
    return columns


def _fit(inputs: np.ndarray, target: np.ndarray, weight: np.ndarray | None = None) -> lgb.Booster:
    return lgb.train(SETTINGS, lgb.Dataset(inputs, target, weight=weight), num_boost_round=TREES)
