"""Read-only measurement of what the model adds to the bookmakers' price.

Run ``python -m dispatcher.measure_edge``. It retrains fixed recipes on the
seasons before 2023-24 and before 2024-25, predicts each of those seasons,
and prints returns, weights, and holdout scores. It does not read a saved
model, score 2025-26, write a file, or write to the database. The whole run
is one read-only transaction, so Postgres refuses a write.

With ``--data-id`` it reads what ``dispatcher.prepare_data`` stored under that
id and does not connect to the database. A ``data`` line then names the commit
and the day behind each market. The other lines are the same either way.

How to read the output was fixed before the first run:

* ``mean`` is the recipe that decides. ``median`` shows the kind of model that
  is live today.
* The model knows something the price does not when ``gain`` is above two
  errors and ``weight`` is positive in both seasons. There are 16 regions
  besides ``all``, so one region alone needs three errors.
* The model is worth betting only when its ``bets`` return is above two
  errors. A return that ``price_only_bets`` also reaches is not the model's.
* A model that does not lead always betting the under has shown no skill.

The ``correction`` lines were added later, with their rules fixed before their
first run. They fit ``backtest.correction`` on all of 2023-24 once and score
it on 2024-25:

* It has learned something the price does not know when ``gain`` is above two
  errors in the region ``all``.
* It replaces the single weight only when ``lead_over_weight`` is also above
  two errors there.
* It is worth betting only when its ``bets`` return is above two errors.
* ``trees=0`` means that it found nothing and kept the price.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Callable, Iterator, Mapping, Sequence
from types import MappingProxyType
from typing import Any

from backtest.correction import fit_correction
from backtest.edge import (
    REGIONS,
    Estimate,
    HoldoutScore,
    PricedProp,
    fit_price_model,
    fit_price_only,
    gain_over,
    lead_over,
    newly_out_minutes,
    price_props,
    prop_key,
    score_holdout,
    score_model,
    side_returns,
)
from backtest.prepared import PreparedMarket, load_prepared
from db.constants import MARKETS
from models.artifacts import S3ArtifactStore
from models.cli import DEFAULT_HYPERPARAMS
from models.contract import LabeledRow, VariantSpec, require_market
from models.history import SELECTION_LINE_SEASONS
from models.model import TrainedModel, fit_model

from dispatcher.prepare_data import market_reader, prepared_key, s3_client
from dispatcher.snapshot_task import connect

RECIPES: Mapping[str, VariantSpec] = MappingProxyType(
    {
        "mean": VariantSpec("pooled", "mean", "direct", False),
        "median": VariantSpec("pooled", "median", "direct", False),
    }
)
PRICES = ("mean", "best")


def main(
    argv: list[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    conn: Any = None,
    s3: Any = None,
) -> int:
    """Print the measurement. Return 0 on success and 1 when nothing can be measured."""
    args = _parser().parse_args(argv)
    env = os.environ if env is None else env
    opened = None
    try:
        markets = tuple(require_market(item.strip()) for item in args.markets.split(","))
        if args.data_id is not None:
            read = _stored_reader(env, s3, args.data_id)
        else:
            if conn is None:
                conn = opened = connect(env)
            conn.execute("SET TRANSACTION READ ONLY")
            read = market_reader(conn, markets, code_sha="measure")
        for line in measure(read, markets, name_source=args.data_id is not None):
            print(line, flush=True)
        return 0
    except (OSError, RuntimeError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    finally:
        if opened is not None:
            opened.close()


def measure(
    read: Callable[[str], PreparedMarket], markets: Sequence[str], *, name_source: bool = False
) -> Iterator[str]:
    """Yield the report lines for ``markets``, reading one market at a time."""
    found: dict[tuple[str, str], list[PricedProp]] = {}
    for market in markets:
        yield from _market_lines(read(market), found, name_source=name_source)
    for recipe in RECIPES:
        by_season = {season: found.get((recipe, season), []) for season in SELECTION_LINE_SEASONS}
        yield from _return_lines(recipe, by_season, markets)
        yield from _weight_lines(recipe, by_season)
        yield from _correction_lines(recipe, by_season)


def _stored_reader(
    env: Mapping[str, str], s3: Any, data_id: str
) -> Callable[[str], PreparedMarket]:
    bucket = env.get("MODELS_BUCKET", "").strip()
    if not bucket:
        raise ValueError("MODELS_BUCKET is required to read prepared data")
    store = S3ArtifactStore(s3_client() if s3 is None else s3, bucket)

    def read(market: str) -> PreparedMarket:
        uri = f"s3://{bucket}/{prepared_key(data_id, market)}/manifest.json"
        prepared = load_prepared(store, uri)
        if prepared.market != market:
            raise ValueError(f"{uri} holds {prepared.market}, not {market}")
        return prepared

    return read


def _market_lines(
    prepared: PreparedMarket,
    found: dict[tuple[str, str], list[PricedProp]],
    *,
    name_source: bool,
) -> Iterator[str]:
    market, rows, lines = prepared.market, prepared.rows, prepared.lines
    if name_source:
        yield f"data market={market} code_sha={prepared.code_sha} read_on={prepared.read_on}"
    for season in SELECTION_LINE_SEASONS:
        in_season = [row for row in rows if row.season == season]
        lined = [row for row in in_season if prop_key(row) in lines]
        if not lined:
            continue
        seen = sum(row.line is not None for row in in_season)
        yield (
            f"coverage market={market} season={season} labeled={len(in_season)} "
            f"stored={len(lined)} seen_at_cutoff={seen}"
        )
        newly_out = newly_out_minutes(in_season)
        for recipe in RECIPES:
            model = train_before(season, rows, market=market, recipe=recipe)
            priced = price_props(
                lined, model.predict(lined), lines, prepared.quotes, newly_out=newly_out
            )
            yield (
                f"priced market={market} season={season} recipe={recipe} "
                f"n={len(priced.props)} unpriced={priced.n_unpriced}"
            )
            found.setdefault((recipe, season), []).extend(priced.props)


def train_before(
    season: str,
    rows: Sequence[LabeledRow],
    *,
    market: str,
    recipe: str,
    weights: Sequence[float] | None = None,
) -> TrainedModel:
    """Fit one recipe on the seasons before ``season``.

    ``weights`` needs rows that are all from before ``season``.
    """
    past = [row for row in rows if row.season < season]
    return fit_model(
        past,
        market=market,
        family="lightgbm",
        variant=RECIPES[recipe],
        hyperparams=DEFAULT_HYPERPARAMS,
        sample_weight=weights,
        trained_through=max((row.game_date_et for row in past), default=None),
        code_sha="measure",
        version=f"measure:{market}:{recipe}:{season}",
    )


def _return_lines(
    recipe: str, by_season: Mapping[str, Sequence[PricedProp]], markets: Sequence[str]
) -> Iterator[str]:
    for season, props in by_season.items():
        for scope in ("all", *markets):
            chosen = [prop for prop in props if REGIONS[scope](prop)]
            for price in PRICES:
                returns = side_returns(chosen, price=price)
                if returns["model"] is None:
                    continue
                overs = sum(prop.side == "over" for prop in chosen) / len(chosen)
                yield (
                    f"returns recipe={recipe} season={season} scope={scope} price={price} "
                    f"n={len(chosen)} over_share={overs:.4f} "
                    + " ".join(_estimate(side, score) for side, score in returns.items())
                    + " "
                    + _estimate("lead_over_under", lead_over(chosen, "under", price=price))
                )


def _weight_lines(recipe: str, by_season: Mapping[str, Sequence[PricedProp]]) -> Iterator[str]:
    for region, holds in REGIONS.items():
        chosen = {
            season: [prop for prop in props if holds(prop)] for season, props in by_season.items()
        }
        for season, props in chosen.items():
            fit = fit_price_model(props)
            if fit is not None:
                yield (
                    f"weight recipe={recipe} season={season} region={region} "
                    f"n={fit.weight.n} {_estimate('weight', fit.weight)}"
                )
        first, second = (chosen[season] for season in SELECTION_LINE_SEASONS)
        score = score_holdout(first, second)
        if score is None:
            continue
        yield (
            f"holdout recipe={recipe} region={region} n={score.gain.n} "
            f"{_gain('gain', score.gain)} {_both_bets(score, len(second))}"
        )


def _correction_lines(recipe: str, by_season: Mapping[str, Sequence[PricedProp]]) -> Iterator[str]:
    first, second = (by_season[season] for season in SELECTION_LINE_SEASONS)
    correction = fit_correction(first)
    if correction is None:
        return
    weighted, price_only = fit_price_model(first), fit_price_only(first)
    for region, holds in REGIONS.items():
        chosen = [prop for prop in second if holds(prop)]
        score = score_model(correction, price_only, chosen)
        if score is None:
            continue
        yield (
            f"correction recipe={recipe} region={region} n={score.gain.n} "
            f"trees={correction.n_trees} {_gain('gain', score.gain)} "
            f"{_gain('lead_over_weight', gain_over(correction, weighted, chosen))} "
            f"{_both_bets(score, len(chosen))}"
        )


def _gain(name: str, estimate: Estimate) -> str:
    return f"{name}={estimate.value:+.6f} {name}_error={estimate.error:.6f}"


def _both_bets(score: HoldoutScore, n_props: int) -> str:
    return (
        f"{_bets('bets', score.bets, n_props)} "
        f"{_bets('price_only_bets', score.price_only_bets, n_props)}"
    )


def _estimate(name: str, estimate: Estimate | None) -> str:
    if estimate is None:
        return f"{name}=none"
    return f"{name}={estimate.value:+.4f} {name}_error={estimate.error:.4f}"


def _bets(name: str, estimate: Estimate | None, n_props: int) -> str:
    if estimate is None:
        return f"{name}=none"
    return f"{_estimate(name, estimate)} {name}_share={estimate.n / n_props:.4f}"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dispatcher.measure_edge",
        description="Measure what the model adds to the price. Reads only.",
    )
    parser.add_argument(
        "--markets",
        default=",".join(MARKETS),
        help="Comma-separated markets. Default: all ten.",
    )
    parser.add_argument(
        "--data-id",
        default=None,
        help="Read the data prepare_data stored under this id, not the database.",
    )
    return parser


if __name__ == "__main__":
    raise SystemExit(main())
