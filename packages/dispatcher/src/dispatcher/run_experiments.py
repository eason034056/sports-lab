"""Try the locked experiments on prepared data without revealing a result.

Run ``python -m dispatcher.run_experiments --data-id <id> --trial``. The list,
the inputs, and the pass marks are locked in
``docs/decisions/model-experiments-2026-27.md``. Its fifth rule says that no
score is read until every experiment has run, so this job can only do a trial.
Scoring is added when all eight experiments are written.

A trial copies the prepared data to a temporary folder first, so a missing
market stops the job before any training. For each experiment it prints how
many props there are, how many inputs are empty, the time, and the most memory
the job has used so far. A market without props in a season stops it.

``empty_share`` is the part of the props at each decision time for which E2 does
not know the absences. ``offers`` counts the prices that E7 may bet on. ``not_tried`` names the
experiments that this commit cannot run.

Before anything is fitted on the results, a coin flip per prop moves each one to
the other side of the line, so the time of the fit says nothing about the real results. A real fit
that keeps trees takes a little longer, because the trial usually keeps none.
The player models still train on the real earlier seasons, as always.

The output is public. It holds totals only.
"""

from __future__ import annotations

import argparse
import os
import random
import resource
import sys
import time
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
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
    Inputs,
    current_inputs,
    fit_correction,
    with_price,
)
from backtest.edge import (
    PricedProp,
    fit_price_model,
    fit_price_only,
    newly_out_minutes,
    price_props,
    prop_key,
)
from backtest.line_moves import MOVE_NAMES, Moves, line_moves, move_inputs
from backtest.market_agreement import AGREEMENT_NAMES, SUMS, agreement_inputs, market_gaps
from backtest.minutes_rate import predict_minutes_times_rate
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
from models.artifacts import LocalArtifactStore, S3ArtifactStore
from models.contract import LabeledRow, require_market
from models.history import SELECTION_LINE_SEASONS

from dispatcher.measure_edge import train_before
from dispatcher.prepare_data import prepared_key, s3_client

RECIPE = "mean"
PRICE_NAMES = ("line", "price", "hours")
NOT_TRIED = ("E8",)


@dataclass(frozen=True, slots=True)
class Experiment:
    """One locked experiment that feeds its own inputs to the shared trees."""

    name: str
    columns: tuple[str, ...]
    inputs: Inputs
    markets: tuple[str, ...] = MARKETS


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


def main(
    argv: list[str] | None = None, *, env: Mapping[str, str] | None = None, s3: Any = None
) -> int:
    """Print the trial. Return 0 on success and 1 on refusal."""
    args = _parser().parse_args(argv)
    env = os.environ if env is None else env
    try:
        if not args.trial:
            raise ValueError("only --trial is allowed until all eight experiments are written")
        markets = tuple(require_market(item.strip()) for item in args.markets.split(","))
        bucket = env.get("MODELS_BUCKET", "").strip()
        if not bucket:
            raise ValueError("MODELS_BUCKET is required to read prepared data")
        store = S3ArtifactStore(s3_client() if s3 is None else s3, bucket)
        with TemporaryDirectory() as folder:
            for line in _trial(store, LocalArtifactStore(Path(folder)), args.data_id, markets):
                print(line, flush=True)
        return 0
    except (OSError, RuntimeError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1


def _trial(
    store: S3ArtifactStore, local: LocalArtifactStore, data_id: str, markets: Sequence[str]
) -> Iterator[str]:
    clock = _Clock()
    copies: dict[str, str] = {}
    with clock.step("read"):
        for market in markets:
            uri = f"s3://{store.bucket}/{prepared_key(data_id, market)}/manifest.json"
            copies[market] = copy_prepared(store, uri, local, market)
    yield clock.line("read")

    found = Found()
    for market in markets:
        with clock.step("props"):
            prepared = load_prepared(local, copies[market])
        if prepared.market != market:
            key = prepared_key(data_id, market)
            raise ValueError(f"{key} holds {prepared.market}, not {market}")
        yield from _add_market(prepared, found, clock)
        del prepared
    yield clock.line("props")
    yield clock.line("E7")

    first, second = (found.props[season] for season in SELECTION_LINE_SEASONS)
    price = fit_price_only(first)
    spreads = {} if price is None else price.spreads
    for experiment in tree_experiments(found):
        with clock.step(experiment.name):
            for season, props in found.props.items():
                yield from _input_lines(experiment, season, props, spreads)
            fitted = fit_correction(first, inputs=experiment.inputs, markets=experiment.markets)
            if fitted is None:
                raise ValueError(f"too few props to fit {experiment.name}")
            fitted.probability_over(second)
        yield clock.line(experiment.name)

    with clock.step("E3"):
        weighted = fit_price_model(_with_predictions(first, found.minutes_rate))
        weighted.probability_over(_with_predictions(second, found.minutes_rate))
    yield clock.line("E3")
    yield f"not_tried experiments={','.join(NOT_TRIED)}"


def tree_experiments(found: Found) -> tuple[Experiment, ...]:
    """Return the experiments that feed the shared trees. ``found`` holds every market."""
    gaps = market_gaps(found.lines, usual_from=found.fit_games)
    return (
        Experiment("E1", CURRENT_INPUT_NAMES, current_inputs),
        Experiment(
            "E2", (*ABSENCE_NAMES, *PRICE_NAMES), with_price(absence_inputs(found.absences))
        ),
        Experiment("E4", (*MOVE_NAMES, *PRICE_NAMES), with_price(move_inputs(found.moves))),
        Experiment(
            "E5",
            (*DISAGREEMENT_NAMES, *PRICE_NAMES),
            with_price(disagreement_inputs(found.disagreements)),
        ),
        Experiment(
            "E6",
            (*AGREEMENT_NAMES, *PRICE_NAMES),
            with_price(agreement_inputs(gaps)),
            markets=tuple(SUMS),
        ),
    )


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


def _add_market(prepared: PreparedMarket, found: Found, clock: _Clock) -> Iterator[str]:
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
        made_up = _with_made_up_results(lined, lines)
        with clock.step("props"):
            model = train_before(season, prepared.rows, market=market, recipe=RECIPE)
            priced = price_props(
                made_up,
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
        with clock.step("E7"):
            if fits:
                spread = result_spread(made_up, lines)
            offers = book_offers(made_up, lines, quotes, spread=spread)
            if fits:
                comparison = fit_price_comparison(offers)
            elif comparison is not None:
                best_bets(comparison, offers)
        yield (
            f"offers experiment=E7 market={market} season={season} "
            f"props={len(np.unique(offers.prop))} n={len(offers.prop)}"
        )
    with clock.step("E4"):
        found.moves.update(line_moves(lines, quotes))
    with clock.step("E5"):
        found.disagreements.update(disagreements(lines, quotes))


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
        description="Try the locked experiments on prepared data. Prints no result.",
    )
    parser.add_argument("--data-id", required=True, help="The id given to prepare_data.")
    parser.add_argument("--trial", action="store_true", help="Required. Check inputs and cost.")
    parser.add_argument(
        "--markets",
        default=",".join(MARKETS),
        help="Comma-separated markets. Default: all ten.",
    )
    return parser


if __name__ == "__main__":
    raise SystemExit(main())
