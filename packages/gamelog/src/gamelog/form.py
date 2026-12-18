"""L10 form at the default line, using the same rules as the Event page.

``apps/web/src/lib/game-log.ts`` does not pick a line. It classifies a stat
with ``sideAgainstLine`` (above the line is an over, below is an under, equal
is a push) and counts those sides in ``summarizeGames``. ``formatHitRate``
prints overs over the window size, and pushes stay in the denominator.
``roundTenth`` rounds the mean and the mean-minus-line delta.

This module copies those four operations. Played games are the ones with
``minutes > 0``, which is the same test ``playedOn`` uses for a teammate.
Zero-minute rows stay in the published file. ``playedOn`` reads that full
``games`` array, so a teammate filter can still see a DNP. ``filterGameLog``
drops ``minutes === 0`` in every window (season, head-to-head, and last
5/10/20) before the average and the hit rate are computed. This module does
the same before its last-10 slice. The default line is the mean of that
window, rounded to the nearest half point the way ``Math.round(mean * 2) / 2``
does for a non-negative number.
Fewer than ten played games use every played game. No played games yield
``0/0`` and a null line.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from gamelog.teams import MARKETS


@dataclass(frozen=True)
class LogForm:
    """Hit rate of one market over the last ten played games.

    ``form`` is the ``formatHitRate`` string, such as ``7/10 · 70%``.
    ``l10_hits`` counts overs only. ``l10_n`` counts overs, unders, and
    pushes. ``default_line`` is null when the player has no played game.
    """

    market: str
    default_line: int | float | None
    l10_hits: int
    l10_unders: int
    l10_pushes: int
    l10_n: int
    average: int | float | None
    delta: int | float | None
    form: str


def round_tenth(value: float) -> float:
    """Round half up to one decimal, matching ``roundTenth`` in ``derive.ts``.

    The extra ``1e-12`` is the same nudge the frontend uses so a value that
    lands just under a tenth because of binary fractions still rounds up.
    A result of zero is returned as positive zero.
    """
    sign = 1.0 if value > 0 else (-1.0 if value < 0 else 0.0)
    scaled = abs(value) * 10 + 0.5 + 1e-12
    rounded = (sign * math.floor(scaled)) / 10
    if rounded == 0:
        return 0.0
    return rounded


def round_half(value: float) -> float:
    """Round half away from zero to the nearest 0.5.

    ``Math.round`` is what a browser does for this step. Python's ``round``
    uses bankers' rounding, so halves go through ``floor(x + 0.5)`` instead.
    """
    scaled = value * 2.0
    if scaled >= 0:
        rounded = math.floor(scaled + 0.5)
    else:
        rounded = math.ceil(scaled - 0.5)
    result = rounded / 2.0
    if result == 0:
        return 0.0
    return result


def js_round(value: float) -> int:
    """Round half away from zero to an integer, matching ``Math.round``."""
    if value >= 0:
        return math.floor(value + 0.5)
    return math.ceil(value - 0.5)


def format_hit_rate(hits: int, total: int) -> str:
    """Print ``hits/total · pct%``, or ``0/0`` when the window is empty.

    The percentage is ``Math.round((hits / total) * 100)``. Pushes are not
    removed from ``total``; the Event page uses the same denominator.
    """
    if total <= 0:
        return "0/0"
    pct = js_round((hits / total) * 100)
    return f"{hits}/{total} · {pct}%"


def side_against_line(value: float, line: float) -> str:
    """Return ``over``, ``under``, or ``push``.

    A push is exact equality, including a stat that lands on an integer
    default line. The comparison is the published JSON number, not a tolerance.
    """
    if value > line:
        return "over"
    if value < line:
        return "under"
    return "push"


def json_number(value: float) -> int | float:
    """Emit an integer when the value is a whole number, otherwise the float."""
    if value == 0:
        return 0
    truncated = math.trunc(value)
    if value == truncated:
        return int(truncated)
    return value


def l10_form(games: list[dict[str, Any]], market: str) -> LogForm:
    """Score ``market`` on the last ten played games at the default line.

    ``games`` is newest first, the order ``build_team_log`` stores. A game
    with ``minutes`` equal to 0 is a DNP and is skipped. The slice after that
    filter is what ``filterGameLog`` returns for the ``l10`` window.
    """
    if market not in MARKETS:
        raise ValueError(f"unknown market: {market}")
    played = [game for game in games if float(game["minutes"]) > 0]
    window = played[:10]
    if not window:
        return LogForm(
            market=market,
            default_line=None,
            l10_hits=0,
            l10_unders=0,
            l10_pushes=0,
            l10_n=0,
            average=None,
            delta=None,
            form="0/0",
        )
    values = [float(game["stats"][market]) for game in window]
    mean = sum(values) / len(values)
    line = round_half(mean)
    hits = 0
    unders = 0
    pushes = 0
    for value in values:
        side = side_against_line(value, line)
        if side == "over":
            hits += 1
        elif side == "under":
            unders += 1
        else:
            pushes += 1
    return LogForm(
        market=market,
        default_line=json_number(line),
        l10_hits=hits,
        l10_unders=unders,
        l10_pushes=pushes,
        l10_n=len(values),
        average=json_number(round_tenth(mean)),
        delta=json_number(round_tenth(mean - line)),
        form=format_hit_rate(hits, len(values)),
    )


def forms_for(games: list[dict[str, Any]]) -> dict[str, LogForm]:
    """Return one ``LogForm`` per market, in ``MARKETS`` order."""
    return {market: l10_form(games, market) for market in MARKETS}
