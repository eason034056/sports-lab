"""L10 form matches sideAgainstLine, summarizeGames, and formatHitRate."""

from __future__ import annotations

from gamelog.form import format_hit_rate, l10_form, round_half, round_tenth, side_against_line


def _game(date: str, minutes: float, pts: float, fg3m: float = 1) -> dict[str, object]:
    stats = {
        "pts": pts,
        "reb": 0,
        "ast": 0,
        "fg3m": fg3m,
        "stl": 0,
        "blk": 0,
        "pr": pts,
        "pa": pts,
        "ra": 0,
        "pra": pts,
    }
    return {"date_et": date, "minutes": minutes, "stats": stats}


def test_empty_window_is_zero_of_zero() -> None:
    """No played game leaves the line unset and prints 0/0."""
    form = l10_form([], "pts")
    assert form.default_line is None
    assert form.l10_n == 0
    assert form.l10_hits == 0
    assert form.average is None
    assert form.delta is None
    assert form.form == "0/0"


def test_exact_line_is_a_push_and_a_short_window_uses_every_game() -> None:
    """Three equal stats push, and fewer than ten games do not pad the count."""
    games = [
        _game("2026-11-06", 20, 10),
        _game("2026-11-05", 20, 10),
        _game("2026-11-04", 20, 10),
    ]
    form = l10_form(games, "pts")
    assert form.default_line == 10
    assert form.l10_n == 3
    assert form.l10_hits == 0
    assert form.l10_unders == 0
    assert form.l10_pushes == 3
    assert form.average == 10
    assert form.delta == 0
    assert form.form == "0/3 · 0%"
    assert side_against_line(10, 10) == "push"
    assert side_against_line(11, 10) == "over"
    assert side_against_line(9, 10) == "under"


def test_zero_minute_rows_are_left_out_of_the_window() -> None:
    """A newest DNP must not shift the last ten or move the default line."""
    played = [_game(f"2026-11-{day:02d}", 30, 10) for day in range(1, 11)]
    dnp = _game("2026-11-11", 0, 99, fg3m=9)
    form = l10_form([dnp, *played], "pts")
    assert form.l10_n == 10
    assert form.default_line == 10
    assert form.l10_pushes == 10
    assert form.l10_hits == 0
    assert form.form == "0/10 · 0%"


def test_hit_rate_rounds_the_percentage_like_the_frontend() -> None:
    """1/3 is 33 percent, the same string formatHitRate returns."""
    assert format_hit_rate(7, 10) == "7/10 · 70%"
    assert format_hit_rate(1, 3) == "1/3 · 33%"
    assert format_hit_rate(0, 0) == "0/0"
    assert round_half(17.6) == 17.5
    assert round_tenth(17.6 - 17.5) == 0.1
