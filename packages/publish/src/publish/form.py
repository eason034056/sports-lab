"""L10 form scored at the prediction median, not at a default mean line."""

from __future__ import annotations

from math import sqrt
from statistics import stdev
from typing import Any

from gamelog.form import (
    format_hit_rate,
    json_number,
    round_tenth,
    side_against_line,
)

STD_FLOOR_RATIO = 0.77
"""The 20th percentile of a ten-game sample standard deviation, over sqrt(mean).

This holds for a Poisson count: ``sqrt(chi2.ppf(0.2, df=9) / 9)``.
"""


def last_ten_std(
    games: list[dict[str, Any]],
    market: str,
    *,
    prediction: float,
    season: str | None = None,
) -> float | None:
    """Return the sample standard deviation over the games ``form_at_line`` scores.

    The site divides the edge by this number. A player with ten identical games
    would rank first on any edge, so the spread never drops below
    ``STD_FLOOR_RATIO * sqrt(prediction)``. Fewer than two played games have no
    spread, so the result is null, not the floor. When ``season`` is set, only
    games from that season enter the window.
    """
    values = _last_ten(games, market, season=season)
    if len(values) < 2:
        return None
    floor = STD_FLOOR_RATIO * sqrt(max(prediction, 0.0))
    return round(max(stdev(values), floor), 3)


def form_at_line(
    games: list[dict[str, Any]],
    market: str,
    line: float | None,
    *,
    as_of: str,
    season: str | None = None,
) -> dict[str, Any]:
    """Score the last ten played games at ``line``.

    ``as_of`` is copied from the prediction. A null line stays null and does
    not invent overs. Zero-minute games stay out of the window. When
    ``season`` is set, prior-season games stay out even if they are still in
    ``games``.
    """
    values = _last_ten(games, market, season=season)
    average = json_number(round_tenth(sum(values) / len(values))) if values else None
    hits = 0
    unders = 0
    pushes = 0
    if line is not None:
        for value in values:
            side = side_against_line(value, line)
            if side == "over":
                hits += 1
            elif side == "under":
                unders += 1
            else:
                pushes += 1
    return {
        "market": market,
        "as_of": as_of,
        "line": None if line is None else json_number(float(line)),
        "l10_hits": hits,
        "l10_unders": unders,
        "l10_pushes": pushes,
        "l10_n": len(values),
        "average": average,
        "delta": (
            None
            if line is None or average is None
            else json_number(round_tenth(float(average) - float(line)))
        ),
        "form": format_hit_rate(hits, len(values)) if line is not None else "0/0",
    }


def _last_ten(
    games: list[dict[str, Any]],
    market: str,
    *,
    season: str | None = None,
) -> list[float]:
    """Return ``market`` for the ten newest games the player appeared in."""
    played = [game for game in games if float(game["minutes"]) > 0]
    if season is not None:
        played = [game for game in played if game.get("season") == season]
    return [float(game["stats"][market]) for game in played[:10]]
