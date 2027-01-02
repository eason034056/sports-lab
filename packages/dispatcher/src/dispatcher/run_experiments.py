"""Try or score the experiments of the current round on prepared data.

The experiments, their inputs, and the decision rules are registered in the newest file
``docs/decisions/model-research-log-<n>.md`` before a score. The pass marks are those of
``docs/decisions/model-experiments-2026-27.md``. Run
``python -m dispatcher.run_experiments --data-id <id>`` with one of these.

``--trial`` shows no real result of 2024-25. It draws every result from the bookmakers'
probability, and then fits and scores as ``--score`` does. The bookmakers are right
in those results, so an experiment that passes level 1 shows an error in the code. Then the
trial fails. The player models still read the real earlier games, as always.

``--score`` runs for real, once. It fits on 2023-24, judges on 2024-25, and prints the
scores and the levels only after everything has run.

Between two rounds ``--score`` is refused. ``--trial`` then reads only 2023-24 and
prints, with its real results, where the recipes win and lose on held-out dates.
Those results are practice data under ``docs/decisions/model-research-rounds.md``.

Every mode copies the data of every market to a temporary folder first, so a
missing one stops the job before any training. A market without props in a season stops it
too. The output is public. It holds totals only.
"""

from __future__ import annotations

import os

# One kind of matrix code on every CPU. The neural network gives other numbers without this. It
# must be set before numpy is loaded.
os.environ["OPENBLAS_CORETYPE"] = "Haswell"

import argparse
import resource
import sys
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import replace
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import numpy as np
from backtest.diagnosis import diagnose
from backtest.edge import (
    Estimate,
    KnownOver,
    PricedProp,
    PriceModel,
    fit_price_model,
    fit_price_only,
    gain_over,
    newly_out_minutes,
    price_props,
    prop_key,
)
from backtest.made_up import with_drawn_results
from backtest.pass_marks import Score, passes, score_experiment
from backtest.player_model import predict_players
from backtest.prepared import PreparedMarket, copy_prepared, load_prepared
from backtest.roi import QuoteKey
from db.constants import MARKETS
from models.artifacts import LocalArtifactStore, S3ArtifactStore
from models.contract import require_market
from models.history import SELECTION_LINE_SEASONS

from dispatcher.measure_edge import train_before
from dispatcher.prepare_data import prepared_key, s3_client

RECIPE = "mean"
# True once the rules of the next score are in the research log.
REGISTERED = True
# The player model of each experiment.
EXPERIMENTS = {"E16": "history_blend"}
# The earlier experiments that the score compares with. An experiment must be ahead of all.
REFERENCES = {"E10": "history"}
SCORED = (*REFERENCES.values(), *EXPERIMENTS.values())
# The player models that the diagnosis compares with the old one, and the leads it prints.
DIAGNOSED = (
    "history",
    "history_linear",
    "history_network",
    "history_catboost",
    "history_blend",
)
LEADS = {
    "lead": "history",
    "lead_over_old": "old",
}
DRAW = 1


Props = dict[str, list[PricedProp]]
Predictions = dict[str, dict[QuoteKey, float]]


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
        seasons = SELECTION_LINE_SEASONS if REGISTERED else SELECTION_LINE_SEASONS[:1]
        found: Props = {season: [] for season in seasons}
        others: Predictions = {}
        for line in _gather(store, args.data_id, markets, found, others, _Clock()):
            print(line, flush=True)
        if not REGISTERED:
            lines = diagnosis_lines(found, others)
        elif args.trial:
            lines = trial_lines(found, others)
        else:
            # No score is shown until everything has run.
            lines = list(score_lines(found, others))
        for line in lines:
            print(line, flush=True)
        return 0
    except (OSError, RuntimeError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1


def diagnosis_lines(found: Props, others: Predictions) -> Iterator[str]:
    """Compare the player models of the last diagnosis on held-out dates of one season."""
    [props] = found.values()
    recipes = recipes_for(props, others, DIAGNOSED)
    for name, fit in recipes.items():
        fitted = fit(props)
        if fitted is None:
            raise ValueError("too few props to diagnose")
        yield f"weight recipe={name} weight={fitted.weight:+.4f}"
    yield from diagnose(props, recipes, leads=LEADS)


def recipes_for(
    props: Sequence[PricedProp], others: Predictions, names: Sequence[str]
) -> dict[str, Callable[[Sequence[PricedProp]], _OtherPrediction | None]]:
    """Return how to fit each named player model on a part of ``props``.

    ``old`` is the current player model, whose prediction is already in the prop.
    """
    old = {prop.key: prop.prediction for prop in props}
    return {
        "old": partial(_fit_other, old),
        **{name: partial(_fit_other, others[name]) for name in names},
    }


class _OtherPrediction:
    """A fitted model that reads another prediction than the one in the prop."""

    def __init__(self, model: PriceModel, predictions: Mapping[QuoteKey, float]) -> None:
        self._model, self._predictions = model, predictions
        self.weight = model.weight.value

    def probability_over(self, props: Sequence[PricedProp]) -> np.ndarray:
        return self._model.probability_over(_with_predictions(props, self._predictions))


def _fit_other(
    predictions: Mapping[QuoteKey, float], props: Sequence[PricedProp]
) -> _OtherPrediction | None:
    fitted = fit_price_model(_with_predictions(props, predictions))
    return None if fitted is None else _OtherPrediction(fitted, predictions)


def _with_predictions(
    props: Sequence[PricedProp], predictions: Mapping[QuoteKey, float]
) -> list[PricedProp]:
    return [replace(prop, prediction=predictions[prop.key]) for prop in props]


def trial_lines(found: Props, others: Predictions) -> Iterator[str]:
    """Score everything on drawn results. An experiment that passes level 1 is an error."""
    drawn = {season: with_drawn_results(props, seed=DRAW) for season, props in found.items()}
    passed = False
    for line in score_lines(drawn, others):
        yield f"drawn {line}"
        passed = passed or "level1=pass" in line
    if passed:
        raise ValueError("an experiment passes on drawn results, so do not score it")


def score_lines(found: Props, others: Predictions) -> Iterator[str]:
    """Fit the experiments on the first season and judge them on the second.

    ``levels`` compares with the old player model. An experiment stands when it passes
    level 2 with a weight above zero and a lead above zero over every reference. The
    self-checks come after.
    """
    first, second = (found[season] for season in SELECTION_LINE_SEASONS)
    price_only = fit_price_only(first)
    recipes = recipes_for([*first, *second], others, SCORED)
    fitted = {name: fit(first) for name, fit in recipes.items()}
    if price_only is None or None in fitted.values():
        raise ValueError("too few props to fit")
    price_over = KnownOver(second, price_only.probability_over(second))
    over = {name: KnownOver(second, fit.probability_over(second)) for name, fit in fitted.items()}
    judge = partial(
        score_experiment,
        price_only=price_over,
        current=over["old"],
        props=second,
        region="all",
        markets=MARKETS,
    )
    clean = [prop for prop in second if prop.clean_injury_clock]

    def leads(name: str, props: Sequence[PricedProp]) -> str:
        return " ".join(
            _number(f"lead_over_{base.lower()}", gain_over(over[name], over[model], props), 6)
            for base, model in REFERENCES.items()
        )

    for experiment, name in EXPERIMENTS.items():
        weight = fitted[name].weight
        score = judge(experiment, model=over[name])
        levels = passes(score)
        yield (
            f"score experiment={experiment} weight={weight:+.4f} {_score_numbers(score)} "
            f"{_number('clean_lead', gain_over(over[name], over['old'], clean), 6)} "
            f"{leads(name, second)}"
        )
        for market, gain in score.market_gains.items():
            chosen = [prop for prop in second if prop.market == market]
            yield (
                f"market experiment={experiment} market={market} {_number('gain', gain, 6)} "
                f"{_number('lead', gain_over(over[name], over['old'], chosen), 6)} "
                f"{leads(name, chosen)} {_number('bets', score.market_bets[market], 4)}"
            )
        yield f"levels experiment={experiment} " + " ".join(
            f"level{level}={'pass' if level in levels else 'fail'}" for level in (1, 2, 3)
        )
        ahead = all(
            lead is not None and lead.value > 0
            for lead in (gain_over(over[name], over[base], second) for base in REFERENCES.values())
        )
        stands = 2 in levels and weight > 0 and ahead
        yield f"decision experiment={experiment} result={'stands' if stands else 'falls'}"
    for name in ("old", *REFERENCES.values()):
        yield f"reference model={name} {_score_numbers(judge(name, model=over[name]))}"


def _gather(
    store: S3ArtifactStore,
    data_id: str,
    markets: Sequence[str],
    found: Props,
    others: Predictions,
    clock: _Clock,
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
            yield from _add_market(prepared, found, others, clock)
            del prepared
    yield clock.line("props")
    yield clock.line("players")


def _add_market(
    prepared: PreparedMarket, found: Props, others: Predictions, clock: _Clock
) -> Iterator[str]:
    market, lines = prepared.market, prepared.lines
    yield f"data market={market} code_sha={prepared.code_sha} read_on={prepared.read_on}"
    for season, props in found.items():
        in_season = [row for row in prepared.rows if row.season == season]
        lined = [row for row in in_season if prop_key(row) in lines]
        if not lined:
            raise ValueError(f"no props for {market} in {season}")
        with clock.step("props"):
            model = train_before(season, prepared.rows, market=market, recipe=RECIPE)
            priced = price_props(
                lined,
                model.predict(lined),
                lines,
                prepared.quotes,
                newly_out=newly_out_minutes(in_season),
            )
        props.extend(priced.props)
        with clock.step("players"):
            keys = [prop_key(row) for row in lined]
            names = SCORED if REGISTERED else DIAGNOSED
            values = predict_players(season, prepared.rows, lined, names=names)
            for name, found_values in values.items():
                others.setdefault(name, {}).update(zip(keys, found_values.tolist(), strict=True))
        yield (
            f"props market={market} season={season} "
            f"n={len(priced.props)} unpriced={priced.n_unpriced}"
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
        description="Try or score the experiments of this round on prepared data.",
    )
    parser.add_argument("--data-id", required=True, help="The id given to prepare_data.")
    parser.add_argument("--trial", action="store_true", help="Show no real result of 2024-25.")
    parser.add_argument("--score", action="store_true", help="Score 2024-25 for real, once.")
    parser.add_argument(
        "--markets",
        default=",".join(MARKETS),
        help="Comma-separated markets. Default: all ten.",
    )
    return parser


if __name__ == "__main__":
    raise SystemExit(main())
