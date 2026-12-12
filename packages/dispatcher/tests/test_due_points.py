"""Due-point windows for 12h, 6h, 3h, and 1h."""

from __future__ import annotations

from datetime import timedelta

import pytest
from conftest import tip_of
from db.constants import SNAPSHOT_POINTS as SCHEMA_POINTS
from dispatcher.plan import plan_due
from dispatcher.points import SNAPSHOT_POINTS, point_is_due
from dispatcher.schedule_doc import parse_schedule

POINTS = (
    ("12h", 12),
    ("6h", 6),
    ("3h", 3),
    ("1h", 1),
)


def test_snapshot_points_match_the_schema_list() -> None:
    """The dispatcher uses the same four lead times the database allows."""
    assert SNAPSHOT_POINTS == SCHEMA_POINTS == ("12h", "6h", "3h", "1h")


@pytest.mark.parametrize(("point", "hours"), POINTS)
def test_point_is_due_on_the_window_boundaries(point: str, hours: int) -> None:
    """A point opens at tip minus its lead and closes when the clock reaches tip."""
    tip = tip_of(7001)
    opening = tip - timedelta(hours=hours)
    assert point_is_due(point, tip, opening - timedelta(seconds=1)) is False
    assert point_is_due(point, tip, opening) is True
    assert point_is_due(point, tip, tip - timedelta(seconds=1)) is True
    assert point_is_due(point, tip, tip) is False
    assert point_is_due(point, tip, tip + timedelta(seconds=1)) is False


def test_fixture_schedule_parses_game_id_and_tip() -> None:
    """The published schedule document yields the two synthetic games."""
    from conftest import schedule_document

    games = parse_schedule(schedule_document())
    assert [(game.game_id, game.tip_utc) for game in games] == [
        (7001, tip_of(7001)),
        (7002, tip_of(7002)),
    ]


def test_multiple_due_points_keep_only_the_latest() -> None:
    """Two hours before tip, 3h is the run point and the earlier openings are missed."""
    tip = tip_of(7001)
    games = parse_schedule(_document_with_tip(tip))
    plan = plan_due(games, tip - timedelta(hours=2))
    assert [(item.game_id, item.point) for item in plan.run] == [(7001, "3h")]
    assert [(item.game_id, item.point) for item in plan.missed] == [
        (7001, "12h"),
        (7001, "6h"),
    ]
    assert plan.run[0].target_at == tip - timedelta(hours=3)


def test_opening_of_12h_has_nothing_earlier_to_miss() -> None:
    """At the 12h boundary only that point is due."""
    tip = tip_of(7001)
    plan = plan_due(parse_schedule(_document_with_tip(tip)), tip - timedelta(hours=12))
    assert [item.point for item in plan.run] == ["12h"]
    assert plan.missed == ()


def test_nothing_is_due_at_or_after_tip() -> None:
    """The window is half-open at tip, so the slate is empty once the game starts."""
    tip = tip_of(7001)
    games = parse_schedule(_document_with_tip(tip))
    for now in (tip, tip + timedelta(seconds=1)):
        plan = plan_due(games, now)
        assert plan.run == ()
        assert plan.missed == ()


def _document_with_tip(tip: object) -> dict[str, object]:
    """Fixture schedule limited to game 7001, with the tip under test."""
    from datetime import datetime

    from conftest import schedule_document

    document = schedule_document()
    game = dict(document["games"][0])
    if not isinstance(tip, datetime):
        raise AssertionError("tip must be a datetime")
    game["tip_utc"] = tip.isoformat()
    return {"generated_at": document["generated_at"], "games": [game]}
