"""The counts of past games never start again, checked on made-up props."""

from __future__ import annotations

from dataclasses import replace

import numpy as np
from backtest.correction import CURRENT_INPUT_NAMES, current_inputs, fit_correction
from backtest.counters import COUNTERS, inputs_without_counters, one_season_later, without_counters
from features.contract import FEATURE_NAMES
from rows import labeled_row
from test_correction import season


def test_only_the_counters_are_blanked_in_the_rows() -> None:
    features = {name: index + 1.0 for index, name in enumerate(FEATURE_NAMES)}
    row = labeled_row(market="pr", features=features)
    row = replace(row, component_features={"pts": features, "reb": features})
    [changed] = without_counters([row])
    for found in (changed.features, *changed.component_features.values()):
        assert {name for name in FEATURE_NAMES if found[name] != features[name]} == set(COUNTERS)
        assert all(found[name] == 0.0 for name in COUNTERS)
    assert set(changed.component_features) == {"pts", "reb"}
    assert (changed.actual, changed.minutes) == (row.actual, row.minutes)


def test_only_the_counters_are_blanked_in_the_inputs() -> None:
    props = season(seed=1, props=20)
    before, after = current_inputs(props, {}), inputs_without_counters(props, {})
    moved = {CURRENT_INPUT_NAMES[i] for i in np.flatnonzero((before != after).any(axis=0))}
    assert moved == set(COUNTERS)


def test_a_rule_on_a_counter_breaks_one_season_later() -> None:
    # The books miss the last games of the season, and only the counter tells them apart.
    def counted(seed: int):
        props = season(seed=seed, markets=("pts",))
        rng = np.random.default_rng(seed)
        last = max(prop.game_date_et for prop in props).toordinal() - 16
        found = {}
        changed = []
        for prop in props:
            late = prop.game_date_et.toordinal() > last
            won = found.setdefault(prop.key[0], rng.random() < (0.2 if late else 0.5))
            count = 235.0 + (prop.game_date_et.toordinal() - last + 143) / 2
            changed.append(
                replace(
                    prop,
                    fair_over=0.5,
                    actual=prop.line + (1 if won else -1),
                    features={**prop.features, "team_games_played": count},
                )
            )
        return changed

    props = counted(1)
    trees = fit_correction(props, n_trees=10)
    early = [prop for prop in props if prop.features["team_games_played"] < 290]
    moved = trees.probability_over(one_season_later(early)) - trees.probability_over(early)
    assert moved.mean() < -0.05
    safe = fit_correction(props, inputs=inputs_without_counters, n_trees=10)
    assert (safe.probability_over(one_season_later(early)) == safe.probability_over(early)).all()
