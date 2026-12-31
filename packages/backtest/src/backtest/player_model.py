"""Stronger predictions of what a player will do, to test against the current ones.

The current player model has 40 small trees on averages of the last 5 and 10 games
and of the season. Every model here has more and deeper trees, and some also see a long history.

The history weighs the games of a player by their age, over all seasons. It uses
only games at least two days earlier, because the night before may still be
playing 12 hours before an early tip.

No model here sees ``COUNTERS``. They count from the first stored season and never
start again, so most of a new season lies above every value in the fit. The
number of games in the history stops at one season for the same reason.

``history_no_reports`` does not see ``REPORTS`` either. Before 2025-12-22 a stored injury
report can be up to 30 minutes from the future. A model without them cannot gain from that.
``history_known_reports`` sees them only when they were surely public, see ``known_reports``.
``history_monthly`` does that too, and is fitted again for every month of the new season.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta
from typing import Literal

import lightgbm as lgb
import numpy as np
from models.contract import LabeledRow, VariantSpec
from models.matrix import design_matrix, feature_columns

from backtest.edge import clean_injury_clock, prop_key

KNOWN_AFTER_DAYS = 2
HALF_LIVES = (15, 40, 120)
HISTORY_NAMES = (
    *(f"{kind}_{games}" for games in HALF_LIVES for kind in ("minutes", "output", "rate")),
    "games",
)
COUNTERS = ("player_games_played", "team_games_played", "opp_games_played")
REPORTS = (
    "injury_report_available",
    "player_injury_out",
    "player_injury_doubtful",
    "player_injury_questionable",
    "player_injury_probable",
    "team_teammates_out",
    "team_teammates_doubtful",
    "team_teammates_questionable",
    "team_missing_min_out",
    "opp_players_out",
)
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
    """Which inputs a model sees, and how it is fitted.

    ``by_minute`` multiplies minutes by output per minute.
    """

    history: bool
    by_minute: bool
    reports: Literal["all", "known", "none"] = "all"
    monthly: bool = False


MODELS: Mapping[str, PlayerModel] = {
    "more_trees": PlayerModel(history=False, by_minute=False),
    "history": PlayerModel(history=True, by_minute=False),
    "history_by_minute": PlayerModel(history=True, by_minute=True),
    "history_no_reports": PlayerModel(history=True, by_minute=False, reports="none"),
    "history_known_reports": PlayerModel(history=True, by_minute=False, reports="known"),
    "history_monthly": PlayerModel(history=True, by_minute=False, reports="known", monthly=True),
}


def predict_players(
    season: str,
    rows: Sequence[LabeledRow],
    upcoming: Sequence[LabeledRow],
    *,
    names: Sequence[str] = tuple(MODELS),
) -> dict[str, np.ndarray]:
    """Return the prediction of each named model for ``upcoming``, a part of ``rows``.

    The models are fitted on the seasons before ``season``. A monthly one also learns from
    the months of ``season`` before the one of the upcoming row. The history of an
    upcoming row also holds the earlier games of its own season.
    """
    past, ahead = _places(season, rows, upcoming)
    base, history = _base(rows), long_history(rows)
    actual = np.array([row.actual for row in rows])
    minutes = np.array([row.minutes for row in rows])
    found: dict[str, np.ndarray] = {}
    for name in names:
        model = MODELS[name]
        inputs = _inputs(model, rows, base, history)
        if model.monthly:
            found[name] = _predict_by_month(rows, past, ahead, inputs, actual)
        elif model.by_minute:
            played = _fit(inputs[past], minutes[past]).predict(inputs[ahead])
            rate = _fit(inputs[past], actual[past] / minutes[past], weight=minutes[past]).predict(
                inputs[ahead]
            )
            found[name] = played * rate
        else:
            found[name] = _fit(inputs[past], actual[past]).predict(inputs[ahead])
    return found


def expected_misses(
    season: str,
    rows: Sequence[LabeledRow],
    upcoming: Sequence[LabeledRow],
    *,
    name: str = "history",
) -> np.ndarray:
    """Return how far the named model is expected to miss each upcoming row.

    A second model learns the absolute misses of the first one on the seasons before
    ``season``, from the same inputs. The first one was fitted on the same rows, so all
    misses are too small. Only their ratios are used.
    """
    past, ahead = _places(season, rows, upcoming)
    if MODELS[name].by_minute or MODELS[name].monthly:
        raise ValueError("only a model with one fit that predicts the total has expected misses")
    inputs = _inputs(MODELS[name], rows, _base(rows), long_history(rows))
    actual = np.array([rows[number].actual for number in past])
    misses = np.abs(actual - _fit(inputs[past], actual).predict(inputs[past]))
    found = _fit(inputs[past], misses).predict(inputs[ahead])
    # A sum of trees can leave the range of its target.
    return np.maximum(found, 0.1 * misses.mean())


def _places(
    season: str, rows: Sequence[LabeledRow], upcoming: Sequence[LabeledRow]
) -> tuple[np.ndarray, np.ndarray]:
    """Return where the rows before ``season`` and the upcoming ones are."""
    place = {prop_key(row): number for number, row in enumerate(rows)}
    past = np.array([number for number, row in enumerate(rows) if row.season < season])
    return past, np.array([place[prop_key(row)] for row in upcoming])


def _base(rows: Sequence[LabeledRow]) -> np.ndarray:
    inputs = design_matrix(rows, BASE, lambda row: row.features, None)
    inputs[:, _columns(COUNTERS)] = 0.0
    return inputs


def _inputs(
    model: PlayerModel, rows: Sequence[LabeledRow], base: np.ndarray, history: np.ndarray
) -> np.ndarray:
    inputs = np.hstack([base, history]) if model.history else base.copy()
    if model.reports != "all":
        known = known_reports(rows) if model.reports == "known" else 0.0
        inputs[:, _columns(REPORTS)] = known
    return inputs


def known_reports(rows: Sequence[LabeledRow]) -> np.ndarray:
    """Return the columns ``REPORTS`` for each row, from a report that was surely public.

    With a clean injury clock that is the row's own report. Without one it is the report of
    the decision time before, which is at least two hours earlier. The first decision time
    has none, so its columns are 0, as for a missing report.
    """
    points: dict[tuple[int, int, str], list[int]] = defaultdict(list)
    for number, row in enumerate(rows):
        points[row.game_id, row.player_id, row.market].append(number)
    columns = np.zeros((len(rows), len(REPORTS)))
    for numbers in points.values():
        numbers.sort(key=lambda number: rows[number].as_of)
        for before, number in zip([None, *numbers], numbers, strict=False):
            source = number if clean_injury_clock(rows[number]) else before
            if source is not None:
                columns[number] = [rows[source].features[name] for name in REPORTS]
    return columns


def _predict_by_month(
    rows: Sequence[LabeledRow],
    past: np.ndarray,
    ahead: np.ndarray,
    inputs: np.ndarray,
    actual: np.ndarray,
) -> np.ndarray:
    """Predict each month with a fit on all results known on its first day."""
    season = rows[ahead[0]].season
    current = [number for number, row in enumerate(rows) if row.season == season]
    months = np.array([rows[number].game_date_et.replace(day=1) for number in ahead])
    found = np.empty(len(ahead))
    for month in sorted(set(months.tolist())):
        until = month - timedelta(days=KNOWN_AFTER_DAYS)
        known = [number for number in current if rows[number].game_date_et <= until]
        fit_on = np.concatenate([past, np.array(known, dtype=past.dtype)])
        chosen = months == month
        found[chosen] = _fit(inputs[fit_on], actual[fit_on]).predict(inputs[ahead[chosen]])
    return found


def _columns(names: Sequence[str]) -> list[int]:
    return [feature_columns(BASE).index(name) for name in names]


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
