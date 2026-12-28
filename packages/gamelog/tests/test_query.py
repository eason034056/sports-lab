"""The through date's season does not need a database."""

from __future__ import annotations

from datetime import date

from gamelog.query import season_label_for


def test_season_label_uses_october_as_the_boundary() -> None:
    """March belongs to the season that started the previous October."""
    assert season_label_for(date(2026, 3, 7)) == "2025-26"
    assert season_label_for(date(2026, 10, 15)) == "2026-27"
    assert season_label_for(date(2026, 9, 30)) == "2025-26"
