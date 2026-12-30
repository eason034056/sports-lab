"""Where a recipe wins or loses inside one season, checked on made-up props."""

from __future__ import annotations

from dataclasses import replace
from functools import partial

import numpy as np
import pytest
from backtest.correction import fit_correction
from backtest.diagnosis import SPLITS, diagnose, held_out, month_of
from backtest.edge import REGIONS, fit_price_model, fit_price_only
from test_correction import season


@pytest.mark.parametrize("split", SPLITS)
def test_no_prop_is_predicted_by_a_fit_that_saw_its_date(split: str) -> None:
    props = season(seed=1, props=800)
    seen: list[set] = []

    def fit(chosen):
        seen.append({prop.game_date_et for prop in chosen})
        return fit_price_only(chosen)

    tested, _ = held_out(props, fit, split)
    dates = [{prop.game_date_et for prop in part} for part in tested]
    assert len(dates) == len(seen)
    assert all(not (fitted & held) for fitted, held in zip(seen, dates, strict=True))
    if split == "forward":
        assert all(max(fitted) < min(held) for fitted, held in zip(seen, dates, strict=True))
        assert len(dates) == 4
    else:
        assert set().union(*dates) == {prop.game_date_et for prop in props}
    if split == "blocks":
        assert all(max(a) < min(b) for a, b in zip(dates, dates[1:], strict=False))


def test_a_pattern_that_lasts_a_few_weeks_helps_only_when_the_dates_are_mixed() -> None:
    # In each fifth of the season one feature has its own value, and one side wins more.
    rng = np.random.default_rng(3)
    props = season(seed=2, props=3_000, markets=("pts",))
    dates = sorted({prop.game_date_et for prop in props})
    part = {day: 5 * index // len(dates) for index, day in enumerate(dates)}
    over_wins = [0.65, 0.35, 0.65, 0.35, 0.65]
    result = {
        prop.key[0]: 1 if rng.random() < over_wins[part[prop.game_date_et]] else -1
        for prop in props
    }
    local = [
        replace(
            prop,
            features={**prop.features, "is_b2b": float(part[prop.game_date_et])},
            actual=prop.line + result[prop.key[0]],
        )
        for prop in props
    ]
    rows = [fields(x) for x in diagnose(local, {"trees": partial(fit_correction, n_trees=10)})]
    errors = {
        row["split"]: float(row["gain"]) / float(row["gain_error"])
        for row in rows
        if row.get("group") == "all"
    }
    assert errors["mixed"] > 2.5
    assert errors["blocks"] < 0
    assert errors["forward"] < 2.5


def fields(line: str) -> dict[str, str]:
    return dict(part.split("=", 1) for part in line.split()[1:])


def test_a_useful_gap_shows_up_in_its_own_market_only() -> None:
    props = [
        replace(prop, prediction=prop.line + (3 if prop.actual > prop.line else -3) * 0.5)
        if prop.market == "pts"
        else prop
        for prop in season(seed=4, props=2_000)
    ]
    rows = [fields(line) for line in diagnose(props, {"current": fit_price_model})]
    gain = {
        row["group"]: float(row["gain"]) / float(row["gain_error"])
        for row in rows
        if row.get("split") == "blocks" and row.get("recipe") == "current"
    }
    assert gain["market:pts"] > 5
    assert gain["market:stl"] < 2
    kinds = {name.split(":")[0] for name in gain}
    assert kinds >= {
        "all",
        "market",
        "point",
        "month",
        "clock",
        "price",
        "current_gap",
        "current_side",
    }


def test_the_bias_of_the_price_is_shown_for_each_part_of_the_season() -> None:
    rows = [
        fields(line)
        for line in diagnose(season(seed=5, props=4_000, under_bias=0.4), {})
        if line.startswith("bias ")
    ]
    assert {row["part"] for row in rows} == {"1", "2", "3", "4", "5"}
    assert np.mean([float(row["over_minus_price"]) for row in rows]) < -0.05


def test_a_month_is_its_number() -> None:
    [prop] = season(seed=1, props=1)[:1]
    assert month_of(prop) == "2023-11"


def test_new_absences_are_shown_only_where_no_later_news_can_leak_in() -> None:
    props = [
        replace(prop, new_minutes_out=25.0 if index % 2 else 0.0, clean_injury_clock=index % 3 == 0)
        for index, prop in enumerate(season(seed=6, props=2_000))
    ]
    rows = [fields(line) for line in diagnose(props, {"current": fit_price_model})]
    [row] = [r for r in rows if r.get("split") == "blocks" and r.get("group") == "new_absence"]
    assert int(row["gain_n"]) == sum(map(REGIONS["new_absence"], props))
