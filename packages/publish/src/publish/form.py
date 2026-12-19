"""L10 form scored at the prediction median, not at a default mean line."""

from __future__ import annotations

from typing import Any

from gamelog.form import (
    format_hit_rate,
    json_number,
    round_tenth,
    side_against_line,
)


def form_at_line(
    games: list[dict[str, Any]],
    market: str,
    line: float | None,
    *,
    as_of: str,
) -> dict[str, Any]:
    """Score the last ten played games at ``line``.

    ``as_of`` is copied from the prediction. A null line stays null and does
    not invent overs. Zero-minute games stay out of the window.
    """
    played = [game for game in games if float(game["minutes"]) > 0]
    window = played[:10]
    values = [float(game["stats"][market]) for game in window]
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
