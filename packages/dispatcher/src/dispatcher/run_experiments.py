"""Try or score the locked experiments on prepared data.

The list, the inputs, and the pass marks are locked in
``docs/decisions/model-experiments-2026-27.md``. Run
``python -m dispatcher.run_experiments --data-id <id>`` with one of these.

``--trial`` shows whether everything can run, and no result of 2024-25. For each experiment
it prints how many props there are, how many inputs are empty, the time, and the
most memory the job has used so far. ``empty_share`` is the part of the props at
each decision time for which E2 does not know the change in absences. ``offers``
counts the prices that E7 may bet on. E8 is tried with every input together.

Before a trial fits anything on the results, a coin flip per prop moves each one
to the other side of the line, so the time of the fit says nothing about the
real results. A real fit that keeps trees takes a little longer, because the
trial usually keeps none. The player models still train on the real earlier
seasons, as always.

``--score`` runs the list for real, once. It fits on 2023-24, judges on 2024-25,
and prints the scores, the levels, and the winner only after the last experiment
has run. E8 joins the inputs of the experiments that pass level 1.

Between two rounds ``--score`` is refused. ``--trial`` then reads only 2023-24 and
prints, with its real results, where the recipes win and lose on held-out dates.
Those results are practice data under ``docs/decisions/model-research-rounds.md``.

Every mode copies the data of every market to a temporary folder first, so a
missing one stops the job before any training. A market without props in a season stops it
too. The output is public. It holds totals only.
"""

from __future__ import annotations

import argparse
import os
import random
import resource
import sys
import time
from collections.abc import Hashable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import numpy as np
from backtest.absences import ABSENCE_NAMES, absence_changes, absence_inputs
from backtest.book_disagreement import (
    DISAGREEMENT_NAMES,
    Disagreement,
    disagreement_inputs,
    disagreements,
)
from backtest.correction import (
    CURRENT_INPUT_NAMES,
    Correction,
    Inputs,
    combine_inputs,
    current_inputs,
    fit_correction,
    with_price,
)
from backtest.counters import inputs_without_counters, one_season_later, without_counters
from backtest.diagnosis import diagnose
from backtest.edge import (
    Estimate,
    KnownOver,
    OverModel,
    PricedProp,
    PriceModel,
    clustered_mean,
    fit_price_model,
    fit_price_only,
    newly_out_minutes,
    price_props,
    prop_key,
)
from backtest.line_moves import MOVE_NAMES, Moves, line_moves, move_inputs
from backtest.market_agreement import AGREEMENT_NAMES, SUMS, agreement_inputs, market_gaps
from backtest.minutes_rate import predict_minutes_times_rate
from backtest.pass_marks import (
    CLEAN,
    Score,
    choose,
    passes,
    passes_comparison,
    score_experiment,
)
from backtest.prepared import PreparedMarket, copy_prepared, load_prepared
from backtest.price_comparison import (
    PriceComparison,
    best_bets,
    book_offers,
    fit_price_comparison,
    result_spread,
)
from backtest.roi import QuoteKey
from db.constants import MARKETS, SNAPSHOT_POINTS
from features.contract import FEATURE_NAMES
from models.artifacts import LocalArtifactStore, S3ArtifactStore
from models.contract import LabeledRow, require_market
from models.history import SELECTION_LINE_SEASONS

from dispatcher.measure_edge import train_before
from dispatcher.prepare_data import prepared_key, s3_client

RECIPE = "mean"
PRICE_NAMES = ("line", "price", "hours")
# True once the experiments of the current round are in ``model-research-log.md``.
# Round 1 is scored. A trial of round 2 shows where the recipes win and lose in 2023-24.
REGISTERED = False
# What round 1 kept for its trees on every current input. All of 2023-24 chose it,
# so the diagnosis of the trees is a little too good.
ROUND_ONE_TREES = 10


@dataclass(frozen=True, slots=True)
class Experiment:
    """One locked experiment that feeds its own inputs to the shared trees.

    ``region`` is where it is judged. ``new`` gives only the columns that no other
    experiment has. E1 has none, because it is every input of the current model.
    """

    name: str
    columns: tuple[str, ...]
    inputs: Inputs
    markets: tuple[str, ...] = MARKETS
    region: str = "all"
    new_names: tuple[str, ...] = ()
    new: Inputs | None = None


@dataclass(slots=True)
class Found:
    """What the experiments need from every market. The rows and quotes are not kept."""

    props: dict[str, list[PricedProp]] = field(
        default_factory=lambda: {season: [] for season in SELECTION_LINE_SEASONS}
    )
    lines: dict[QuoteKey, float] = field(default_factory=dict)
    fit_games: set[int] = field(default_factory=set)
    minutes_rate: dict[QuoteKey, float] = field(default_factory=dict)
    absences: dict[QuoteKey, float] = field(default_factory=dict)
    moves: dict[QuoteKey, Moves] = field(default_factory=dict)
    disagreements: dict[QuoteKey, Disagreement] = field(default_factory=dict)
    # Predictions of player models that do not see the counters. Only a diagnosis fills it.
    no_counters: dict[str, dict[QuoteKey, float]] | None = None
    # The date and profit of each E7 bet on the second season.
    bets: dict[str, list[tuple[Hashable, float]]] = field(default_factory=dict)


def main(
    argv: list[str] | None = None, *, env: Mapping[str, str] | None = None, s3: Any = None
) -> int:
    """Print the trial or the scores. Return 0 on success and 1 on refusal."""
    args = _parser().parse_args(argv)
    env = os.environ if env is None else env
    try:
        if args.trial == args.score:
            raise ValueError("choose either --trial or --score")
        markets = tuple(require_market(item.strip()) for item in args.markets.split(","))
        if len(set(markets)) != len(markets):
            raise ValueError("a market is named twice")
        if args.score and not REGISTERED:
            raise ValueError("the experiments of this round are not registered yet")
        if args.score and set(markets) != set(MARKETS):
            raise ValueError("--score needs all ten markets")
        bucket = env.get("MODELS_BUCKET", "").strip()
        if not bucket:
            raise ValueError("MODELS_BUCKET is required to read prepared data")
        store = S3ArtifactStore(s3_client() if s3 is None else s3, bucket)
        # The order decides how the days are split for the fit.
        markets = tuple(sorted(markets, key=MARKETS.index))
        prepared_key(args.data_id, markets[0])  # Refuses a bad id before it is printed.
        print(f"run mode={'trial' if args.trial else 'score'} data_id={args.data_id}", flush=True)
        found, clock = Found(), _Clock()
        if not REGISTERED:
            found.props = {SELECTION_LINE_SEASONS[0]: []}
            found.no_counters = {"current": {}, "minutes_rate": {}}
        made_up = args.trial and REGISTERED
        for line in _gather(store, args.data_id, markets, found, clock, made_up=made_up):
            print(line, flush=True)
        if not REGISTERED:
            lines = diagnosis_lines(found)
        elif args.trial:
            lines = _trial(found, clock)
        else:
            # No score is shown until the last experiment has run.
            lines = list(score_lines(found))
        for line in lines:
            print(line, flush=True)
        return 0
    except (OSError, RuntimeError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1


def diagnosis_lines(found: Found) -> Iterator[str]:
    """Show where the recipes of round 1 win and lose on held-out dates of the first season."""
    [props] = found.props.values()
    rate = found.minutes_rate
    both = {prop.key: (prop.prediction + rate[prop.key]) / 2 for prop in props}
    trees = partial(fit_correction, n_trees=ROUND_ONE_TREES)
    yield from diagnose(
        props,
        {
            "posted_price": lambda chosen: _PostedPrice(),
            "current": fit_price_model,
            "minutes_rate": partial(_fit_other, rate),
            "average": partial(_fit_other, both),
            "trees": trees,
            "trees_later": lambda chosen: _OneSeasonLater(trees(chosen)),
            "trees_no_counters": partial(trees, inputs=inputs_without_counters),
            **{
                f"{name}_no_counters": partial(_fit_other, predictions)
                for name, predictions in (found.no_counters or {}).items()
            },
        },
    )


class _PostedPrice:
    """The bookmakers' probability without any fitted term."""

    def probability_over(self, props: Sequence[PricedProp]) -> np.ndarray:
        return np.array([prop.fair_over for prop in props])


class _OneSeasonLater:
    """A fitted model that meets the same props with the counters of the next season."""

    def __init__(self, model: OverModel) -> None:
        self._model = model

    def probability_over(self, props: Sequence[PricedProp]) -> np.ndarray:
        return self._model.probability_over(one_season_later(props))


class _OtherPrediction:
    """A fitted price model that reads another prediction than the one in the prop."""

    def __init__(self, model: PriceModel, predictions: Mapping[QuoteKey, float]) -> None:
        self._model, self._predictions = model, predictions

    def probability_over(self, props: Sequence[PricedProp]) -> np.ndarray:
        return self._model.probability_over(_with_predictions(props, self._predictions))


def _fit_other(
    predictions: Mapping[QuoteKey, float], props: Sequence[PricedProp]
) -> _OtherPrediction | None:
    fitted = fit_price_model(_with_predictions(props, predictions))
    return None if fitted is None else _OtherPrediction(fitted, predictions)


def _trial(found: Found, clock: _Clock) -> Iterator[str]:
    first, second = (found.props[season] for season in SELECTION_LINE_SEASONS)
    price = fit_price_only(first)
    spreads = {} if price is None else price.spreads
    single = tree_experiments(found)
    # The scores decide what E8 combines. A trial takes the largest case.
    for experiment in (*single, combination(single)):
        with clock.step(experiment.name):
            for season, props in found.props.items():
                yield from _input_lines(experiment, season, props, spreads)
            _fit(experiment, first).probability_over(second)
        yield clock.line(experiment.name)
    with clock.step("E3"):
        _fit_minutes_rate(found)
    yield clock.line("E3")


def score_lines(found: Found) -> Iterator[str]:
    """Fit every experiment on the first season and judge it on the second."""
    first, second = (found.props[season] for season in SELECTION_LINE_SEASONS)
    price_only, current = fit_price_only(first), fit_price_model(first)
    if price_only is None or current is None:
        raise ValueError("too few props to fit the price")
    judge = partial(
        score_experiment,
        price_only=KnownOver(second, price_only.probability_over(second)),
        current=KnownOver(second, current.probability_over(second)),
        props=second,
    )
    single = tree_experiments(found)
    models: dict[str, KnownOver] = {}
    levels: dict[str, set[int]] = {}
    n_inputs: dict[str, int] = {}

    def score(name: str, model: KnownOver, about: str, region: str, markets: Sequence[str]):
        found_score = judge(name, model=model, region=region, markets=markets)
        models[name], levels[name] = model, passes(found_score)
        yield from _score_text(found_score, about, levels[name])

    for experiment in single:
        fitted = _fit(experiment, first)
        n_inputs[experiment.name] = len(experiment.columns)
        yield from score(
            experiment.name,
            KnownOver(second, fitted.probability_over(second)),
            f"inputs={len(experiment.columns)} trees={fitted.n_trees}",
            experiment.region,
            experiment.markets,
        )
    n_inputs["E3"] = len(FEATURE_NAMES)
    yield from score(
        "E3",
        KnownOver(second, _fit_minutes_rate(found)),
        f"inputs={n_inputs['E3']}",
        CLEAN,
        MARKETS,
    )
    passed = [experiment for experiment in single if 1 in levels[experiment.name]]
    combined = combination(passed)
    if combined is None:
        names = ",".join(experiment.name for experiment in passed) or "none"
        yield f"not_run experiment=E8 passed={names}"
    else:
        fitted = _fit(combined, first)
        n_inputs["E8"] = len(combined.columns)
        yield from score(
            "E8",
            KnownOver(second, fitted.probability_over(second)),
            f"inputs={len(combined.columns)} trees={fitted.n_trees} "
            f"combines={','.join(experiment.name for experiment in passed)}",
            combined.region,
            combined.markets,
        )
    yield from _comparison_text(found.bets)
    reference = judge("current", model=judge.keywords["current"], region="all", markets=MARKETS)
    yield f"reference model=current region=all {_score_numbers(reference)}"
    clean = {name for name in models if name in ("E2", "E3")}
    if combined is not None and combined.region == CLEAN:
        clean.add("E8")
    best = choose(levels, models, n_inputs, clean, judge.keywords["price_only"], second)
    if best is None:
        yield "winner experiment=none"
    else:
        yield (
            f"winner experiment={best.name} level={best.level} region={best.region} "
            f"second={best.second or 'none'} "
            f"tie={'yes' if best.tie else 'no'} {_number('lead', best.lead, 6)}"
        )


def _gather(
    store: S3ArtifactStore,
    data_id: str,
    markets: Sequence[str],
    found: Found,
    clock: _Clock,
    *,
    made_up: bool,
) -> Iterator[str]:
    with TemporaryDirectory() as folder:
        local = LocalArtifactStore(Path(folder))
        copies: dict[str, str] = {}
        with clock.step("read"):
            for market in markets:
                uri = f"s3://{store.bucket}/{prepared_key(data_id, market)}/manifest.json"
                copies[market] = copy_prepared(store, uri, local, market)
        yield clock.line("read")
        for market in markets:
            with clock.step("props"):
                prepared = load_prepared(local, copies[market])
            if prepared.market != market:
                key = prepared_key(data_id, market)
                raise ValueError(f"{key} holds {prepared.market}, not {market}")
            yield from _add_market(prepared, found, clock, made_up=made_up)
            del prepared
    yield clock.line("props")
    yield clock.line("E7")


def tree_experiments(found: Found) -> tuple[Experiment, ...]:
    """Return the experiments that feed the shared trees. ``found`` holds every market."""
    gaps = market_gaps(found.lines, usual_from=found.fit_games)
    return (
        Experiment("E1", CURRENT_INPUT_NAMES, current_inputs),
        _with_new("E2", ABSENCE_NAMES, absence_inputs(found.absences), region=CLEAN),
        _with_new("E4", MOVE_NAMES, move_inputs(found.moves)),
        _with_new("E5", DISAGREEMENT_NAMES, disagreement_inputs(found.disagreements)),
        _with_new("E6", AGREEMENT_NAMES, agreement_inputs(gaps), markets=tuple(SUMS)),
    )


def combination(passed: Sequence[Experiment]) -> Experiment | None:
    """Return E8, which joins the inputs of the experiments that passed. It needs two."""
    if len(passed) < 2:
        return None
    new = [experiment for experiment in passed if experiment.new is not None]
    with_current = len(new) < len(passed)
    return Experiment(
        "E8",
        (
            *(CURRENT_INPUT_NAMES if with_current else ()),
            *(name for experiment in new for name in experiment.new_names),
            *(() if with_current else PRICE_NAMES),
        ),
        combine_inputs([experiment.new for experiment in new], with_current=with_current),
        region=CLEAN if any(experiment.region == CLEAN for experiment in passed) else "all",
    )


def _with_new(
    name: str,
    new_names: tuple[str, ...],
    new: Inputs,
    *,
    markets: tuple[str, ...] = MARKETS,
    region: str = "all",
) -> Experiment:
    return Experiment(
        name, (*new_names, *PRICE_NAMES), with_price(new), markets, region, new_names, new
    )


def _fit(experiment: Experiment, props: Sequence[PricedProp]) -> Correction:
    fitted = fit_correction(props, inputs=experiment.inputs, markets=experiment.markets)
    if fitted is None:
        raise ValueError(f"too few props to fit {experiment.name}")
    return fitted


def _fit_minutes_rate(found: Found) -> np.ndarray:
    """Fit E3 on the first season and return its probabilities for the second."""
    first, second = (
        _with_predictions(found.props[season], found.minutes_rate)
        for season in SELECTION_LINE_SEASONS
    )
    fitted = fit_price_model(first)
    if fitted is None:
        raise ValueError("too few props to fit E3")
    return fitted.probability_over(second)


def minutes_rate_predictions(
    season: str, rows: Sequence[LabeledRow], upcoming: Sequence[LabeledRow], *, market: str
) -> list[float]:
    """Return the E3 prediction of each upcoming row, trained on the seasons before."""
    past = [row for row in rows if row.season < season]
    return predict_minutes_times_rate(
        past,
        upcoming,
        fit=lambda changed, weights: train_before(
            season, changed, market=market, recipe=RECIPE, weights=weights
        ),
    )


def _add_market(
    prepared: PreparedMarket, found: Found, clock: _Clock, *, made_up: bool
) -> Iterator[str]:
    market, lines, quotes = prepared.market, prepared.lines, prepared.quotes
    yield f"data market={market} code_sha={prepared.code_sha} read_on={prepared.read_on}"
    comparison: PriceComparison | None = None
    spread = 0.0
    for season, props in found.props.items():
        in_season = [row for row in prepared.rows if row.season == season]
        lined = [row for row in in_season if prop_key(row) in lines]
        if not lined:
            raise ValueError(f"no props for {market} in {season}")
        fits = season == SELECTION_LINE_SEASONS[0]
        judged = _with_made_up_results(lined, lines) if made_up else lined
        with clock.step("props"):
            model = train_before(season, prepared.rows, market=market, recipe=RECIPE)
            priced = price_props(
                judged,
                model.predict(lined),
                lines,
                quotes,
                newly_out=newly_out_minutes(in_season),
            )
        props.extend(priced.props)
        yield (
            f"props market={market} season={season} "
            f"n={len(priced.props)} unpriced={priced.n_unpriced}"
        )
        if fits:
            found.fit_games.update(row.game_id for row in lined)
        found.lines.update((prop_key(row), lines[prop_key(row)]) for row in lined)
        with clock.step("E2"):
            found.absences.update(absence_changes(in_season))
        with clock.step("E3"):
            predictions = minutes_rate_predictions(season, prepared.rows, lined, market=market)
            found.minutes_rate.update(zip(map(prop_key, lined), predictions, strict=True))
        if found.no_counters is not None:
            with clock.step("no_counters"):
                _predict_without_counters(found.no_counters, prepared, season, lined)
        with clock.step("E7"):
            if fits:
                spread = result_spread(judged, lines)
            offers = book_offers(judged, lines, quotes, spread=spread)
            if fits:
                comparison = fit_price_comparison(offers)
            else:
                found.bets[market] = [] if comparison is None else best_bets(comparison, offers)
        yield (
            f"offers experiment=E7 market={market} season={season} "
            f"props={len(np.unique(offers.prop))} n={len(offers.prop)}"
        )
    with clock.step("E4"):
        found.moves.update(line_moves(lines, quotes))
    with clock.step("E5"):
        found.disagreements.update(disagreements(lines, quotes))


def _predict_without_counters(
    found: dict[str, dict[QuoteKey, float]],
    prepared: PreparedMarket,
    season: str,
    lined: Sequence[LabeledRow],
) -> None:
    market = prepared.market
    past = without_counters([row for row in prepared.rows if row.season < season])
    upcoming, keys = without_counters(lined), [prop_key(row) for row in lined]
    model = train_before(season, past, market=market, recipe=RECIPE)
    found["current"].update(zip(keys, model.predict(upcoming), strict=True))
    rate = minutes_rate_predictions(season, past, upcoming, market=market)
    found["minutes_rate"].update(zip(keys, rate, strict=True))


def _with_made_up_results(
    rows: Sequence[LabeledRow], lines: Mapping[QuoteKey, float]
) -> list[LabeledRow]:
    # The market in the seed keeps the coins of two markets apart.
    coin = random.Random(rows[0].market)
    flips: dict[tuple[int, int], bool] = {}
    changed = []
    for row in rows:
        flip = flips.setdefault((row.game_id, row.player_id), coin.random() < 0.5)
        other = 2 * lines[prop_key(row)] - row.actual
        changed.append(replace(row, actual=other) if flip else row)
    return changed


def _with_predictions(
    props: Sequence[PricedProp], predictions: Mapping[QuoteKey, float]
) -> list[PricedProp]:
    return [replace(prop, prediction=predictions[prop.key]) for prop in props]


def _input_lines(
    experiment: Experiment, season: str, props: Sequence[PricedProp], spreads: Mapping[str, float]
) -> Iterator[str]:
    props = [prop for prop in props if prop.market in experiment.markets]
    if not props:
        raise ValueError(f"no props for {experiment.name} in {season}")
    empty = np.isnan(experiment.inputs(props, spreads))
    yield (
        f"inputs experiment={experiment.name} season={season} n={len(props)} "
        f"columns={empty.shape[1]} with_empty={int(empty.any(axis=1).sum())}"
    )
    if experiment.name == "E2":
        # A team without an injury list is most likely long before tip.
        for point in SNAPSHOT_POINTS:
            at_point = empty[[prop.snapshot_point == point for prop in props]].any(axis=1)
            if len(at_point):
                yield (
                    f"empty_share experiment=E2 season={season} point={point} n={len(at_point)} "
                    f"empty={int(at_point.sum())} share={at_point.mean():.3f}"
                )
    for name, count in zip(experiment.columns, empty.sum(axis=0).tolist(), strict=True):
        if count:
            yield f"empty experiment={experiment.name} season={season} input={name} n={count}"


def _score_text(score: Score, about: str, levels: set[int]) -> Iterator[str]:
    yield f"score experiment={score.name} region={score.region} {about} {_score_numbers(score)}"
    for market, gain in score.market_gains.items():
        yield (
            f"market experiment={score.name} market={market} {_number('gain', gain, 6)} "
            f"{_number('bets', score.market_bets[market], 4)}"
        )
    yield f"levels experiment={score.name} " + " ".join(
        f"level{level}={'pass' if level in levels else 'fail'}" for level in (1, 2, 3)
    )


def _score_numbers(score: Score) -> str:
    return " ".join(
        [
            _number("gain", score.gain, 6),
            _number("clean_gain", score.clean_gain, 6),
            _number("lead", score.lead, 6),
            _number("bets", score.bets, 4),
            _number("price_only_bets", score.price_only_bets, 4),
        ]
    )


def _comparison_text(bets: Mapping[str, Sequence[tuple[Hashable, float]]]) -> Iterator[str]:
    whole = clustered_mean(bet for group in bets.values() for bet in group)
    by_market = {market: clustered_mean(group) for market, group in bets.items()}
    yield f"score experiment=E7 region=all {_number('bets', whole, 4)}"
    for market, estimate in by_market.items():
        yield f"market experiment=E7 market={market} {_number('bets', estimate, 4)}"
    level = "pass" if passes_comparison(whole, by_market) else "fail"
    yield f"levels experiment=E7 level3={level}"


def _number(name: str, estimate: Estimate | None, digits: int) -> str:
    if estimate is None:
        return f"{name}=none"
    return (
        f"{name}={estimate.value:+.{digits}f} {name}_error={estimate.error:.{digits}f} "
        f"{name}_n={estimate.n}"
    )


class _Clock:
    """Adds up the time of each step, because one step can run once per market."""

    def __init__(self) -> None:
        self.seconds: dict[str, float] = {}

    @contextmanager
    def step(self, name: str) -> Iterator[None]:
        started = time.monotonic()
        yield
        self.seconds[name] = self.seconds.get(name, 0.0) + time.monotonic() - started

    def line(self, name: str) -> str:
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        # macOS counts bytes and Linux counts kilobytes.
        peak_gb = peak / (1e9 if sys.platform == "darwin" else 1e6)
        return f"cost step={name} seconds={self.seconds[name]:.0f} peak_so_far_gb={peak_gb:.1f}"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dispatcher.run_experiments",
        description="Try or score the locked experiments on prepared data.",
    )
    parser.add_argument("--data-id", required=True, help="The id given to prepare_data.")
    parser.add_argument("--trial", action="store_true", help="Show no score of 2024-25.")
    parser.add_argument("--score", action="store_true", help="Run the locked list for real.")
    parser.add_argument(
        "--markets",
        default=",".join(MARKETS),
        help="Comma-separated markets. Default: all ten.",
    )
    return parser


if __name__ == "__main__":
    raise SystemExit(main())
