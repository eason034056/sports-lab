"""Grade the season's stored predictions, by model and by day.

A prediction is a bet when it has a line, picks a side of it, the player
played, and a book posted a price for both sides of that line. Every other
prediction is counted under the first reason that rules it out. All rates are
over the same bets, and the return is the one ``backtest.roi`` defines.

The report is rebuilt from the database each time. A corrected box score or a
run that failed needs no repair, and the same rows give the same report.

Each prediction is reduced to a ``Tally`` as soon as it is graded. Tallies
add up, so a day, a market, and a season are sums of the same small numbers,
and only one market and snapshot point is in memory at a time.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, fields
from datetime import date
from operator import add, attrgetter
from typing import Any

from db.median import VendorQuote
from features.contract import MARKET_COMPONENTS

from backtest.clv import clv_for_pick
from backtest.gate import gate_combos, label_side
from backtest.lines import load_quotes_from_db
from backtest.roi import lower_bound, mean_payout

_SEASON_SQL = """
SELECT season
FROM games
WHERE game_date_et <= %(through)s
ORDER BY tip_utc DESC
LIMIT 1
"""

_PREDICTIONS_SQL = """
SELECT ps.game_id, ps.player_id, ps.model_version, ps.prediction, ps.line,
       g.game_date_et,
       box.game_id IS NOT NULL AS played,
       box.pts, box.reb, box.ast, box.fg3m, box.stl, box.blk,
       (
           SELECT close.line
           FROM odds_median close
           WHERE close.game_id = ps.game_id
             AND close.player_id = ps.player_id
             AND close.market = ps.market
             AND close.tip_utc = ps.tip_utc
             AND close.available_at < close.tip_utc
           ORDER BY close.available_at DESC
           LIMIT 1
       ) AS close_line
FROM prediction_snapshots ps
JOIN games g ON g.game_id = ps.game_id AND g.tip_utc = ps.tip_utc
LEFT JOIN player_game_stats box
  ON box.game_id = ps.game_id
 AND box.player_id = ps.player_id
 AND box."min" > 0
WHERE ps.market = %(market)s
  AND ps.snapshot_point = %(snapshot_point)s
  AND ps.status = 'active'
  AND g.season = %(season)s
  AND g.game_date_et <= %(through)s
ORDER BY g.game_date_et, ps.game_id, ps.player_id
"""


@dataclass(frozen=True, slots=True)
class Tally:
    """Counts and sums over graded predictions. Two tallies add up to one."""

    predictions: int = 0
    no_line: int = 0
    no_side: int = 0
    no_result: int = 0
    unpriced: int = 0
    bets: int = 0
    wins: int = 0
    losses: int = 0
    profit: float = 0.0
    favorite_profit: float = 0.0
    clv: float = 0.0
    error: float = 0.0
    line_error: float = 0.0

    def __add__(self, other: Tally) -> Tally:
        return Tally(*map(add, _values(self), _values(other)))


_values = attrgetter(*(field.name for field in fields(Tally)))


@dataclass(frozen=True, slots=True)
class _Slice:
    """The predictions that share one tally."""

    model: str
    day: date
    market: str
    snapshot_point: str


def build_forward_report(conn: Any, *, through: date) -> dict[str, Any]:
    """Return the results of the season that was on at ``through``, up to that day."""
    season = _season(conn, through)
    tallies: dict[_Slice, Tally] = defaultdict(Tally)
    for market, point in gate_combos():
        rows = conn.execute(
            _PREDICTIONS_SQL,
            {"market": market, "snapshot_point": point, "season": season, "through": through},
        ).fetchall()
        quotes = load_quotes_from_db(
            conn,
            market=market,
            snapshot_point=point,
            game_ids=sorted({row["game_id"] for row in rows}),
        )
        for row in rows:
            model = str(row["model_version"]).partition(":")[0]
            key = (row["game_id"], row["player_id"], market, point)
            tallies[_Slice(model, row["game_date_et"], market, point)] += _grade(
                row, MARKET_COMPONENTS[market], quotes.get(key, ())
            )
    models = {key.model for key in tallies}
    return {
        "season": season,
        "through": through.isoformat(),
        "models": [
            _model_report(name, {key: tally for key, tally in tallies.items() if key.model == name})
            for name in sorted(models)
        ],
    }


def _season(conn: Any, through: date) -> str:
    row = conn.execute(_SEASON_SQL, {"through": through}).fetchone()
    if row is None:
        raise ValueError(f"no game on or before {through.isoformat()}")
    return str(row["season"])


def _grade(
    row: Mapping[str, Any], components: Sequence[str], quotes: Sequence[VendorQuote]
) -> Tally:
    if row["line"] is None:
        return Tally(predictions=1, no_line=1)
    line, prediction = float(row["line"]), float(row["prediction"])
    side = label_side(prediction, line)
    if side is None:
        return Tally(predictions=1, no_side=1)
    parts = [row[name] for name in components]
    if not row["played"] or None in parts:
        return Tally(predictions=1, no_result=1)
    payout = mean_payout(quotes, line)
    if payout is None:
        return Tally(predictions=1, unpriced=1)
    actual = float(sum(parts))
    winner = label_side(actual, line)
    return Tally(
        predictions=1,
        bets=1,
        wins=int(winner == side),
        losses=int(winner not in (side, None)),
        profit=payout.profit(side, actual=actual, line=line),
        favorite_profit=payout.favorite_profit(actual=actual, line=line),
        clv=clv_for_pick(side, pick_line=line, close_line=float(row["close_line"])),
        error=abs(prediction - actual),
        line_error=abs(line - actual),
    )


def _model_report(name: str, tallies: Mapping[_Slice, Tally]) -> dict[str, Any]:
    days = sorted({key.day for key in tallies})
    played = {(key.market, key.snapshot_point) for key in tallies}
    return {
        "model": name,
        "total": _score(tallies.items()),
        "days": [
            {
                "date": day.isoformat(),
                **_score(item for item in tallies.items() if item[0].day == day),
            }
            for day in days
        ],
        "cells": [
            {
                "market": market,
                "snapshot_point": point,
                **_score(
                    item
                    for item in tallies.items()
                    if (item[0].market, item[0].snapshot_point) == (market, point)
                ),
            }
            for market, point in gate_combos()
            if (market, point) in played
        ],
    }


def _score(tallies: Iterable[tuple[_Slice, Tally]]) -> dict[str, Any]:
    by_day: dict[date, Tally] = defaultdict(Tally)
    for key, tally in tallies:
        by_day[key.day] += tally
    total = sum(by_day.values(), Tally())
    bound = lower_bound([(day.profit, day.bets) for _, day in sorted(by_day.items()) if day.bets])
    return {
        "predictions": total.predictions,
        "no_line": total.no_line,
        "no_side": total.no_side,
        "no_result": total.no_result,
        "unpriced": total.unpriced,
        "bets": total.bets,
        "roi": _rate(total.profit, total.bets),
        "roi_ci_low": None if bound is None else round(bound, 4),
        "favorite_roi": _rate(total.favorite_profit, total.bets),
        "hit_rate": _rate(total.wins, total.wins + total.losses),
        "clv": _rate(total.clv, total.bets),
        "mae": _rate(total.error, total.bets),
        "line_mae": _rate(total.line_error, total.bets),
    }


def _rate(amount: float, count: int) -> float | None:
    return round(amount / count, 4) if count else None
