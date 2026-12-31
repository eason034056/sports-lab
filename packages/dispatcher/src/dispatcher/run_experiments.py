"""Try or score the experiments of the current round on prepared data.

The experiments, their inputs, and the decision rules are registered in
``docs/decisions/model-research-log-2.md`` before this runs. The pass marks are those of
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

import argparse
import os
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
from backtest.pass_marks import Score, choose, passes, score_experiment
from backtest.player_model import expected_misses, predict_players
from backtest.prepared import PreparedMarket, copy_prepared, load_prepared
from backtest.roi import QuoteKey
from backtest.signals import Scales, TermModel, fit_terms, gap, lookup
from db.constants import MARKETS
from models.artifacts import LocalArtifactStore, S3ArtifactStore
from models.contract import require_market
from models.history import SELECTION_LINE_SEASONS

from dispatcher.measure_edge import train_before
from dispatcher.prepare_data import prepared_key, s3_client

RECIPE = "mean"
# True once the experiments of the current round are in ``model-research-log-2.md``. E10 and
# E11, below, are scored. A trial of round 4 asks in 2023-24 what the lead of E10 needs.
REGISTERED = False
# The player model of each experiment, from the simplest to the most complex.
EXPERIMENTS = {"E10": "history", "E11": "both"}
SCORED = ("history", "history_by_minute")
DIAGNOSED = ("history", "history_no_reports")
WITH_POINTS = ("pts", "pr", "pa", "pra")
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
    """Ask on held-out dates of one season what the lead of E10 needs and what adds to it.

    ``old`` is the current player model and ``history`` is E10. ``no_reports`` is E10
    without the injury report. ``own_spread`` divides the gap of E10 by the expected miss
    of that player and game. ``points`` has a second weight for markets with points.
    """
    [props] = found.values()
    history, misses = others["history"], others["expected_miss"]
    own_gap = {prop.key: (history[prop.key] - prop.line) / misses[prop.key] for prop in props}
    recipes = {
        "old": partial(_fit_other, {prop.key: prop.prediction for prop in props}),
        "history": partial(_fit_other, history),
        "no_reports": partial(_fit_other, others["history_no_reports"]),
        "own_spread": partial(
            _fit_other, history, fit=partial(fit_terms, terms={"own_gap": lookup(own_gap)})
        ),
        "points": partial(
            _fit_other,
            history,
            fit=partial(fit_terms, terms={"gap": gap, "points_gap": points_gap}),
        ),
    }
    for name, fit in recipes.items():
        fitted = fit(props)
        if fitted is None:
            raise ValueError("too few props to diagnose")
        weights = (
            fitted.model.weights
            if isinstance(fitted.model, TermModel)
            else {"gap": fitted.model.weight.value}
        )
        for term, weight in weights.items():
            yield f"weight recipe={name} term={term} weight={weight:+.4f}"
    yield from diagnose(props, recipes, leads={"lead": "history", "lead_over_old": "old"})


def points_gap(props: Sequence[PricedProp], scales: Scales) -> np.ndarray:
    """Return the gap in the markets that count points, and 0 in the others."""
    return gap(props, scales) * np.array([prop.market in WITH_POINTS for prop in props])


class _OtherPrediction:
    """A fitted model that reads another prediction than the one in the prop."""

    def __init__(
        self, model: PriceModel | TermModel, predictions: Mapping[QuoteKey, float]
    ) -> None:
        self.model, self._predictions = model, predictions

    def probability_over(self, props: Sequence[PricedProp]) -> np.ndarray:
        return self.model.probability_over(_with_predictions(props, self._predictions))


def _fit_other(
    predictions: Mapping[QuoteKey, float],
    props: Sequence[PricedProp],
    *,
    fit: Callable[[Sequence[PricedProp]], PriceModel | TermModel | None] = fit_price_model,
) -> _OtherPrediction | None:
    fitted = fit(_with_predictions(props, predictions))
    return None if fitted is None else _OtherPrediction(fitted, predictions)


def _with_predictions(
    props: Sequence[PricedProp], predictions: Mapping[QuoteKey, float]
) -> list[PricedProp]:
    return [replace(prop, prediction=predictions[prop.key]) for prop in props]


def trial_lines(found: Props, others: Predictions) -> Iterator[str]:
    """Score everything on drawn results. An experiment that passes level 1 is an error."""
    drawn = {season: with_drawn_results(props, seed=DRAW) for season, props in found.items()}
    passed = False
    for line in score_lines(drawn, others, show_misses=False):
        yield f"drawn {line}"
        passed = passed or "level1=pass" in line
    if passed:
        raise ValueError("an experiment passes on drawn results, so do not score it")


def score_lines(found: Props, others: Predictions, *, show_misses: bool = True) -> Iterator[str]:
    """Fit E10 and E11 on the first season and judge them on the second.

    A drawn result keeps its distance to the line. So a trial must not show the
    squared misses, which would tell something about the real results.
    """
    first, second = (found[season] for season in SELECTION_LINE_SEASONS)
    predictions = {**others, "both": _average(others)}
    price_only, current = fit_price_only(first), fit_price_model(first)
    if price_only is None or current is None:
        raise ValueError("too few props to fit")
    price_over = KnownOver(second, price_only.probability_over(second))
    current_over = KnownOver(second, current.probability_over(second))
    judge = partial(
        score_experiment,
        price_only=price_over,
        current=current_over,
        props=second,
        region="all",
        markets=MARKETS,
    )
    kept: dict[str, set[int]] = {}
    models: dict[str, KnownOver] = {}
    for experiment, name in EXPERIMENTS.items():
        fitted = _fit_other(predictions[name], first)
        if fitted is None:
            raise ValueError("too few props to fit")
        model = KnownOver(second, fitted.probability_over(second))
        score = judge(experiment, model=model)
        levels = passes(score)
        yield (
            f"score experiment={experiment} {_number('weight', fitted.model.weight, 4)} "
            f"{_score_numbers(score)}"
        )
        for market, gain in score.market_gains.items():
            chosen = [prop for prop in second if prop.market == market]
            misses = ""
            if show_misses:
                better = _with_predictions(chosen, predictions[name])
                misses = (
                    f" squared_miss={_squared_miss(better):.4f} "
                    f"current_squared_miss={_squared_miss(chosen):.4f}"
                )
            yield (
                f"market experiment={experiment} market={market} {_number('gain', gain, 6)} "
                f"{_number('lead', gain_over(model, current_over, chosen), 6)} "
                f"{_number('bets', score.market_bets[market], 4)}{misses}"
            )
        yield f"levels experiment={experiment} " + " ".join(
            f"level{level}={'pass' if level in levels else 'fail'}" for level in (1, 2, 3)
        )
        keep = 2 in levels and fitted.model.weight.value > 0
        yield f"decision experiment={experiment} result={'keep' if keep else 'drop'}"
        if keep:
            kept[experiment], models[experiment] = levels, model
    yield f"reference model=current {_score_numbers(judge('current', model=current_over))}"
    order = {name: place for place, name in enumerate(EXPERIMENTS)}
    best = choose(kept, models, order, (), price_over, second)
    if best is None:
        yield "winner experiment=none"
    else:
        yield (
            f"winner experiment={best.name} level={best.level} second={best.second or 'none'} "
            f"tie={'yes' if best.tie else 'no'} {_number('lead', best.lead, 6)}"
        )


def _average(others: Predictions) -> dict[QuoteKey, float]:
    """Return the player model ``both``."""
    by_minute = others["history_by_minute"]
    return {key: (value + by_minute[key]) / 2 for key, value in others["history"].items()}


def _squared_miss(props: Sequence[PricedProp]) -> float:
    return float(np.mean([(prop.actual - prop.prediction) ** 2 for prop in props]))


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
            if not REGISTERED:
                values["expected_miss"] = expected_misses(season, prepared.rows, lined)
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
