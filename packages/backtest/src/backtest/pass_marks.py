"""Decide which experiments pass, with the marks locked before the first run.

The rules are in ``docs/decisions/model-experiments-2026-27.md``. Every check
except the clean-clock gain looks at the main region of the experiment.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass

from backtest.edge import (
    REGIONS,
    Estimate,
    OverModel,
    PricedProp,
    gain_over,
    score_model,
)

MARK = 2.5
CLEAN = "clean_injury_clock"


@dataclass(frozen=True, slots=True)
class Score:
    """What one experiment did on the test season.

    ``lead`` is its gain over the current model. ``gain`` and ``lead`` cover every
    market. The returns and the per-market numbers cover only the markets that
    the experiment applies to. A missing one counts as not
    positive.
    """

    name: str
    region: str
    gain: Estimate | None
    clean_gain: Estimate | None
    lead: Estimate | None
    bets: Estimate | None
    price_only_bets: Estimate | None
    market_gains: Mapping[str, Estimate | None]
    market_bets: Mapping[str, Estimate | None]


@dataclass(frozen=True, slots=True)
class Choice:
    """The best experiment.

    ``lead`` is over the second in the same level, on the props of ``region``. It
    can be negative after a tie, when the one with fewer inputs was behind.
    """

    name: str
    second: str | None
    lead: Estimate | None
    tie: bool
    region: str
    level: int


def score_experiment(
    name: str,
    *,
    model: OverModel,
    price_only: OverModel,
    current: OverModel,
    props: Sequence[PricedProp],
    region: str,
    markets: Collection[str],
) -> Score:
    """Score a fitted model on props it has not seen."""
    main = _inside(props, region)
    applies = [prop for prop in main if prop.market in markets]
    returns = score_model(model, price_only, applies)
    by_market = {
        market: score_model(model, price_only, [prop for prop in main if prop.market == market])
        for market in markets
    }
    return Score(
        name=name,
        region=region,
        gain=gain_over(model, price_only, main),
        clean_gain=gain_over(model, price_only, _inside(props, CLEAN)),
        lead=gain_over(model, current, main),
        bets=None if returns is None else returns.bets,
        price_only_bets=None if returns is None else returns.price_only_bets,
        market_gains={m: None if s is None else s.gain for m, s in by_market.items()},
        market_bets={m: None if s is None else s.bets for m, s in by_market.items()},
    )


def passes(score: Score) -> set[int]:
    """Return the levels that the experiment passes. Levels 2 and 3 need level 1."""
    learned = (
        _clear(score.gain)
        and _positive(score.clean_gain)
        and _most_are_positive(score.market_gains)
    )
    if not learned:
        return set()
    levels = {1}
    if _clear(score.lead):
        levels.add(2)
    price_only = score.price_only_bets
    beats_price = price_only is None or (
        score.bets is not None and score.bets.value > price_only.value
    )
    if passes_comparison(score.bets, score.market_bets) and beats_price:
        levels.add(3)
    return levels


def passes_comparison(bets: Estimate | None, by_market: Mapping[str, Estimate | None]) -> bool:
    """Return whether a price comparison without a player model passes level 3."""
    return _clear(bets) and _most_are_positive(by_market)


def choose(
    levels: Mapping[str, Collection[int]],
    models: Mapping[str, OverModel],
    n_inputs: Mapping[str, int],
    on_clean_clock: Collection[str],
    price_only: OverModel,
    props: Sequence[PricedProp],
) -> Choice | None:
    """Pick the winner. ``None`` when nothing passes level 2 or 3.

    Level 3 comes first. Within a level the largest gain wins. When one of
    ``on_clean_clock`` is in that level, all are compared on a clean injury
    clock. A lead below the mark is a tie, and fewer inputs win it.
    """
    for level in (3, 2):
        group = [name for name, passed in levels.items() if level in passed]
        if group:
            break
    else:
        return None
    region = CLEAN if set(group) & set(on_clean_clock) else "all"
    compared = _inside(props, region)
    gains = {name: gain_over(models[name], price_only, compared) for name in group}
    ranked = sorted(group, key=lambda name: gains[name].value, reverse=True)
    if len(ranked) == 1:
        return Choice(ranked[0], None, None, tie=False, region=region, level=level)
    first, second = ranked[:2]
    lead = gain_over(models[first], models[second], compared)
    tie = not _clear(lead)
    if tie and n_inputs[second] < n_inputs[first]:
        first, second = second, first
        lead = gain_over(models[first], models[second], compared)
    return Choice(first, second, lead, tie, region, level)


def _inside(props: Sequence[PricedProp], region: str) -> list[PricedProp]:
    return [prop for prop in props if REGIONS[region](prop)]


def _clear(estimate: Estimate | None) -> bool:
    return estimate is not None and estimate.value > MARK * estimate.error


def _positive(estimate: Estimate | None) -> bool:
    return estimate is not None and estimate.value > 0


def _most_are_positive(estimates: Mapping[str, Estimate | None]) -> bool:
    return 2 * sum(map(_positive, estimates.values())) > len(estimates)
