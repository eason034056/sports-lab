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

Before a fit, a coin flip per prop moves the result to the other side of the
line, so the time of the fit says nothing about the real results. A real fit
that keeps trees takes a little longer, because the trial usually keeps none.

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
from dataclasses import dataclass, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import numpy as np
from backtest.correction import CURRENT_INPUT_NAMES, Inputs, current_inputs, fit_correction
from backtest.edge import PricedProp, fit_price_only, newly_out_minutes, price_props, prop_key
from backtest.prepared import PreparedMarket, copy_prepared, load_prepared
from db.constants import MARKETS
from models.artifacts import LocalArtifactStore, S3ArtifactStore
from models.contract import require_market
from models.history import SELECTION_LINE_SEASONS

from dispatcher.measure_edge import train_before
from dispatcher.prepare_data import prepared_key, s3_client

RECIPE = "mean"


@dataclass(frozen=True, slots=True)
class Experiment:
    """One locked experiment that feeds its own inputs to the shared trees."""

    name: str
    columns: tuple[str, ...]
    inputs: Inputs


EXPERIMENTS: tuple[Experiment, ...] = (Experiment("E1", CURRENT_INPUT_NAMES, current_inputs),)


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
    started = time.monotonic()
    copies: dict[str, str] = {}
    for market in markets:
        uri = f"s3://{store.bucket}/{prepared_key(data_id, market)}/manifest.json"
        copies[market] = copy_prepared(store, uri, local, market)
    yield _cost("read", started)

    started = time.monotonic()
    by_season: dict[str, list[PricedProp]] = {season: [] for season in SELECTION_LINE_SEASONS}
    for market in markets:
        prepared = load_prepared(local, copies[market])
        if prepared.market != market:
            key = prepared_key(data_id, market)
            raise ValueError(f"{key} holds {prepared.market}, not {market}")
        yield from _add_props(prepared, by_season)
        del prepared
    yield _cost("props", started)

    first, second = (by_season[season] for season in SELECTION_LINE_SEASONS)
    first = _with_made_up_results(first)
    price = fit_price_only(first)
    spreads = {} if price is None else price.spreads
    for experiment in EXPERIMENTS:
        started = time.monotonic()
        for season, props in zip(SELECTION_LINE_SEASONS, (first, second), strict=True):
            yield from _input_lines(experiment, season, props, spreads)
        fitted = fit_correction(first, inputs=experiment.inputs)
        if fitted is None:
            raise ValueError(f"too few props to fit {experiment.name}")
        fitted.probability_over(second)
        yield _cost(experiment.name, started)


def _add_props(
    prepared: PreparedMarket, by_season: Mapping[str, list[PricedProp]]
) -> Iterator[str]:
    market, lines = prepared.market, prepared.lines
    yield f"data market={market} code_sha={prepared.code_sha} read_on={prepared.read_on}"
    for season, found in by_season.items():
        in_season = [row for row in prepared.rows if row.season == season]
        lined = [row for row in in_season if prop_key(row) in lines]
        if not lined:
            raise ValueError(f"no props for {market} in {season}")
        model = train_before(season, prepared.rows, market=market, recipe=RECIPE)
        priced = price_props(
            lined,
            model.predict(lined),
            lines,
            prepared.quotes,
            newly_out=newly_out_minutes(in_season),
        )
        found.extend(priced.props)
        yield (
            f"props market={market} season={season} "
            f"n={len(priced.props)} unpriced={priced.n_unpriced}"
        )


def _with_made_up_results(props: Sequence[PricedProp]) -> list[PricedProp]:
    coin = random.Random(0)
    flips: dict[tuple[int, int, str], bool] = {}
    changed = []
    for prop in props:
        flip = flips.setdefault(prop.key[:3], coin.random() < 0.5)
        changed.append(replace(prop, actual=2 * prop.line - prop.actual) if flip else prop)
    return changed


def _input_lines(
    experiment: Experiment, season: str, props: Sequence[PricedProp], spreads: Mapping[str, float]
) -> Iterator[str]:
    empty = np.isnan(experiment.inputs(props, spreads))
    yield (
        f"inputs experiment={experiment.name} season={season} n={len(props)} "
        f"columns={empty.shape[1]} with_empty={int(empty.any(axis=1).sum())}"
    )
    for name, count in zip(experiment.columns, empty.sum(axis=0).tolist(), strict=True):
        if count:
            yield f"empty experiment={experiment.name} season={season} input={name} n={count}"


def _cost(step: str, started: float) -> str:
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    # macOS counts bytes and Linux counts kilobytes.
    peak_gb = peak / (1e9 if sys.platform == "darwin" else 1e6)
    return f"cost step={step} seconds={time.monotonic() - started:.0f} peak_so_far_gb={peak_gb:.1f}"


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
