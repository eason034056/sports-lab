"""Find where a recipe wins or loses against the price inside one season.

Each prop is predicted by a fit without the props of its date. ``mixed`` holds
out every fifth date, as the choice of the number of trees does. ``blocks`` holds
out one fifth of the season at a time. ``forward`` learns only from the parts
before. A pattern that lasts a few weeks can help in ``mixed`` and hurt in the
other two. In ``mixed`` and ``blocks``, an input made from past results may carry
a held-out result into the fit through a later prop.

``current_gap`` and ``current_side`` compare the line with the prediction of the
current model, whichever recipe is scored. The gain is over a price that is fitted again on the
same training dates. The lead is over another recipe, by default the one named ``current``.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from types import MappingProxyType

import numpy as np

from backtest.edge import (
    REGIONS,
    Estimate,
    KnownOver,
    OverModel,
    PricedProp,
    clustered_mean,
    fit_price_only,
    gain_over,
    line_gaps,
    score_model,
)

Fit = Callable[[Sequence[PricedProp]], OverModel | None]
SPLITS = ("mixed", "blocks", "forward")
PARTS = 5


def held_out(
    props: Sequence[PricedProp], fit: Fit, split: str
) -> tuple[list[list[PricedProp]], KnownOver]:
    """Return the held-out props of each fit, and P(over) for all of them."""
    dates = sorted({prop.game_date_et for prop in props})
    part_of = {
        day: index % PARTS if split == "mixed" else PARTS * index // len(dates)
        for index, day in enumerate(dates)
    }
    parts = np.array([part_of[prop.game_date_et] for prop in props])
    tested: list[list[PricedProp]] = []
    over: list[np.ndarray] = []
    for number in range(1 if split == "forward" else 0, PARTS):
        known = parts < number if split == "forward" else parts != number
        model = fit([prop for prop, use in zip(props, known, strict=True) if use])
        if model is None:
            raise ValueError("too few props to diagnose")
        chosen = [prop for prop, part in zip(props, parts, strict=True) if part == number]
        tested.append(chosen)
        over.append(model.probability_over(chosen))
    return tested, KnownOver([prop for part in tested for prop in part], np.concatenate(over))


def diagnose(
    props: Sequence[PricedProp],
    recipes: Mapping[str, Fit],
    *,
    leads: Mapping[str, str] = MappingProxyType({"lead": "current"}),
) -> Iterator[str]:
    """Print the gain of every recipe over the price, in total and by group.

    ``leads`` names each lead to print and the recipe that it is over. A recipe that
    is not there is replaced by the price.
    """
    whole = fit_price_only(props)
    if whole is None:
        raise ValueError("too few props to diagnose")
    yield from _bias(props)
    gaps = dict(zip((p.key for p in props), line_gaps(props, whole.spreads).tolist(), strict=True))
    for split in SPLITS:
        tested, price = held_out(props, fit_price_only, split)
        chosen = [prop for part in tested for prop in part]
        groups = _groups(chosen, gaps)
        models = {name: held_out(props, fit, split)[1] for name, fit in recipes.items()}
        for name, model in models.items():
            for group, members in groups.items():
                score = score_model(model, price, members)
                if score is not None:
                    over = " ".join(
                        _number(name, gain_over(model, models.get(base, price), members), 6)
                        for name, base in leads.items()
                    )
                    yield (
                        f"diagnosis recipe={name} split={split} group={group} "
                        f"{_number('gain', score.gain, 6)} "
                        f"{over} {_number('bets', score.bets, 4)} "
                        f"{_number('price_only_bets', score.price_only_bets, 4)}"
                    )


def month_of(prop: PricedProp) -> str:
    return f"{prop.game_date_et:%Y-%m}"


def _bias(props: Sequence[PricedProp]) -> Iterator[str]:
    """Show how often the over wins compared with the posted price, through the season."""
    dates = sorted({prop.game_date_et for prop in props})
    part_of = {day: PARTS * index // len(dates) + 1 for index, day in enumerate(dates)}
    misses: dict[tuple[str, int], list] = {}
    for prop in props:
        if prop.winner is not None:
            miss = (prop.winner == "over") - prop.fair_over
            misses.setdefault((prop.market, part_of[prop.game_date_et]), []).append(
                (prop.game_date_et, miss)
            )
    for (market, part), pairs in misses.items():
        found = clustered_mean(pairs)
        yield f"bias market={market} part={part} {_number('over_minus_price', found, 4)}"


def _groups(
    props: Sequence[PricedProp], gaps: Mapping[tuple, float]
) -> dict[str, list[PricedProp]]:
    found: dict[str, list[PricedProp]] = {"all": list(props)}
    for prop in props:
        favorite, gap = max(prop.fair_over, 1 - prop.fair_over), abs(gaps[prop.key])
        for group in (
            f"market:{prop.market}",
            f"point:{prop.snapshot_point}",
            f"month:{month_of(prop)}",
            f"clock:{'clean' if prop.clean_injury_clock else 'late'}",
            f"price:{'even' if favorite < 0.52 else 'near' if favorite < 0.56 else 'far'}",
            f"current_gap:{'small' if gap < 0.1 else 'medium' if gap < 0.3 else 'large'}",
            f"current_side:{prop.side}",
        ):
            found.setdefault(group, []).append(prop)
        if REGIONS["new_absence"](prop):
            found.setdefault("new_absence", []).append(prop)
    return dict(sorted(found.items()))


def _number(name: str, estimate: Estimate | None, digits: int) -> str:
    if estimate is None:
        return f"{name}=none"
    return (
        f"{name}={estimate.value:+.{digits}f} {name}_error={estimate.error:.{digits}f} "
        f"{name}_n={estimate.n}"
    )
