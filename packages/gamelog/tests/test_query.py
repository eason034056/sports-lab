"""The through date's season and Eastern cutoff do not need a database."""

from __future__ import annotations

from datetime import UTC, date, datetime

from gamelog.query import season_label_for, visibility_cutoff


def test_season_label_uses_october_as_the_boundary() -> None:
    """March belongs to the season that started the previous October."""
    assert season_label_for(date(2026, 3, 7)) == "2025-26"
    assert season_label_for(date(2026, 10, 15)) == "2026-27"
    assert season_label_for(date(2026, 9, 30)) == "2025-26"


def test_visibility_cutoff_is_the_next_eastern_midnight_across_dst() -> None:
    """Spring-forward and fall-back midnights are both 05:00 UTC the next day.

    2026-03-08 00:00 is still Eastern Standard Time, before the 02:00 jump.
    2026-11-02 00:00 is Eastern Standard Time again, after the clocks fall back.
    """
    assert visibility_cutoff(date(2026, 3, 7)) == datetime(2026, 3, 8, 5, 0, tzinfo=UTC)
    assert visibility_cutoff(date(2026, 11, 1)) == datetime(2026, 11, 2, 5, 0, tzinfo=UTC)
