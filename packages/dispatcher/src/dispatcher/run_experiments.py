"""Try or score the experiments of the current round on prepared data.

The experiments, their inputs, and the decision rules are registered in the newest file
``docs/decisions/model-research-log-<n>.md`` before this runs. The pass marks are those of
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
from backtest.pass_marks import MARK, Score, choose, passes, score_experiment
from backtest.player_model import expected_misses, predict_players
from backtest.prepared import PreparedMarket, copy_prepared, load_prepared
from backtest.roi import QuoteKey
from backtest.signals import TermModel, fit_terms, lookup
from db.constants import MARKETS
from models.artifacts import LocalArtifactStore, S3ArtifactStore
from models.contract import require_market
from models.history import SELECTION_LINE_SEASONS

from dispatcher.measure_edge import train_before
from dispatcher.prepare_data import prepared_key, s3_client

RECIPE = "mean"
# True once the experiments of the current round are in the research log.
REGISTERED = False
# The recipe of each experiment, from the simplest to the most complex.
EXPERIMENTS = {"E12": "no_reports", "E13": "own_spread", "E14": "clean_own_spread"}
# Only a recipe that never reads the injury report may go to the mock exam.
FOR_EXAM = ("E12", "E14")
PLAYER_MODELS = ("history", "history_no_reports")
# The player models that the diagnosis compares with the old one, and the leads it prints.
DIAGNOSED = ("history", "history_no_reports", "history_earlier_reports", "history_monthly")
LEADS = {
    "lead": "history",
    "lead_over_old": "old",
    "lead_over_no_reports": "history_no_reports",
    "lead_over_earlier_reports": "history_earlier_reports",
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
    """Compare the player models of round 5 on held-out dates of one season."""
    [props] = found.values()
    old = {prop.key: prop.prediction for prop in props}
    recipes = {
        "old": partial(_fit_other, old),
        **{name: partial(_fit_other, others[name]) for name in DIAGNOSED},
    }
    for name, fit in recipes.items():
        fitted = fit(props)
        if fitted is None:
            raise ValueError("too few props to diagnose")
        yield f"weight recipe={name} weight={fitted.weight:+.4f}"
    yield from diagnose(props, recipes, leads=LEADS)


def recipes_for(
    props: Sequence[PricedProp], others: Predictions
) -> dict[str, Callable[[Sequence[PricedProp]], _OtherPrediction | None]]:
    """Return how to fit each recipe of the last score, round 4, on a part of ``props``.

    ``old`` is the current player model and ``history`` is E10. ``no_reports`` is E10
    without the injury report. The other two divide the gap by the expected miss of that
    player and game: ``own_spread`` for E10 and ``clean_own_spread`` for ``no_reports``.
    """

    def own_spread(name: str) -> Callable[[Sequence[PricedProp]], _OtherPrediction | None]:
        predictions, misses = others[name], others[f"{name}_miss"]
        own_gap = {p.key: (predictions[p.key] - p.line) / misses[p.key] for p in props}
        fit = partial(fit_terms, terms={"own_gap": lookup(own_gap)})
        return partial(_fit_other, predictions, fit=fit)

    return {
        "old": partial(_fit_other, {prop.key: prop.prediction for prop in props}),
        "history": partial(_fit_other, others["history"]),
        "no_reports": partial(_fit_other, others["history_no_reports"]),
        "own_spread": own_spread("history"),
        "clean_own_spread": own_spread("history_no_reports"),
    }


class _OtherPrediction:
    """A fitted model that reads another prediction than the one in the prop."""

    def __init__(
        self, model: PriceModel | TermModel, predictions: Mapping[QuoteKey, float]
    ) -> None:
        self._model, self._predictions = model, predictions
        if isinstance(model, TermModel):
            [self.weight] = model.weights.values()
        else:
            self.weight = model.weight.value

    def probability_over(self, props: Sequence[PricedProp]) -> np.ndarray:
        return self._model.probability_over(_with_predictions(props, self._predictions))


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
    for line in score_lines(drawn, others):
        yield f"drawn {line}"
        passed = passed or "level1=pass" in line
    if passed:
        raise ValueError("an experiment passes on drawn results, so do not score it")


def score_lines(found: Props, others: Predictions) -> Iterator[str]:
    """Fit the experiments on the first season and judge them on the second.

    ``levels`` compares with the old player model, as for E10. ``keep`` needs a lead over
    E10. ``exam`` says whether the agent may recommend the recipe for the mock exam.
    """
    first, second = (found[season] for season in SELECTION_LINE_SEASONS)
    price_only = fit_price_only(first)
    fitted = {name: fit(first) for name, fit in recipes_for([*first, *second], others).items()}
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
    for_exam: dict[str, set[int]] = {}
    for experiment, name in EXPERIMENTS.items():
        weight = fitted[name].weight
        score = judge(experiment, model=over[name])
        levels = passes(score)
        lead = gain_over(over[name], over["history"], second)
        clean = [prop for prop in second if prop.clean_injury_clock]
        yield (
            f"score experiment={experiment} weight={weight:+.4f} {_score_numbers(score)} "
            f"{_number('clean_lead', gain_over(over[name], over['old'], clean), 6)} "
            f"{_number('lead_over_e10', lead, 6)}"
        )
        for market, gain in score.market_gains.items():
            chosen = [prop for prop in second if prop.market == market]
            yield (
                f"market experiment={experiment} market={market} {_number('gain', gain, 6)} "
                f"{_number('lead', gain_over(over[name], over['old'], chosen), 6)} "
                f"{_number('lead_over_e10', gain_over(over[name], over['history'], chosen), 6)} "
                f"{_number('bets', score.market_bets[market], 4)}"
            )
        yield f"levels experiment={experiment} " + " ".join(
            f"level{level}={'pass' if level in levels else 'fail'}" for level in (1, 2, 3)
        )
        keep = 2 in levels and weight > 0 and lead.value > MARK * lead.error
        exam = experiment in FOR_EXAM and 2 in levels and weight > 0
        yield (
            f"decision experiment={experiment} result={'keep' if keep else 'drop'} "
            f"exam={'yes' if exam else 'no'}"
        )
        if exam:
            for_exam[experiment] = levels
    for name in ("old", "history"):
        yield f"reference model={name} {_score_numbers(judge(name, model=over[name]))}"
    order = {name: place for place, name in enumerate(EXPERIMENTS)}
    models = {experiment: over[EXPERIMENTS[experiment]] for experiment in for_exam}
    best = choose(for_exam, models, order, (), price_over, second)
    if best is None:
        yield "for_exam experiment=none"
    else:
        yield (
            f"for_exam experiment={best.name} level={best.level} second={best.second or 'none'} "
            f"tie={'yes' if best.tie else 'no'} {_number('lead', best.lead, 6)}"
        )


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
            names = PLAYER_MODELS if REGISTERED else DIAGNOSED
            values = predict_players(season, prepared.rows, lined, names=names)
            for name in PLAYER_MODELS if REGISTERED else ():
                values[f"{name}_miss"] = expected_misses(season, prepared.rows, lined, name=name)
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
