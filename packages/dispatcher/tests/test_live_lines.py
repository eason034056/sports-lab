"""Main line, cross-book median, and live prop parsing. No database."""

from __future__ import annotations

import json
from copy import deepcopy
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from db.median import InsufficientBdlOverlap, VendorQuote, main_ou_median, select_main_line
from dispatcher.live_lines import (
    SnapshotJob,
    _main_book_line,
    cross_book_median,
    parse_live_props,
)
from dispatcher.snapshot_task import parse_snapshot_batch, run_from_environment

FIXTURES = Path(__file__).resolve().parents[2] / "ingest" / "tests" / "fixtures" / "synthetic"
TIP = datetime(2026, 1, 15, 17, 0, tzinfo=UTC)
NOW = datetime(2026, 1, 15, 5, 0, tzinfo=UTC)

FULL_GAME = (
    ("points", "pts"),
    ("rebounds", "reb"),
    ("assists", "ast"),
    ("threes", "fg3m"),
    ("steals", "stl"),
    ("blocks", "blk"),
    ("points_rebounds", "pr"),
    ("points_assists", "pa"),
    ("rebounds_assists", "ra"),
    ("points_rebounds_assists", "pra"),
)


def _load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _quote(
    vendor: str,
    line: str,
    over: int | None,
    under: int | None,
    *,
    overlap: bool = True,
) -> VendorQuote:
    return VendorQuote(
        vendor=vendor,
        line=Decimal(line),
        over_odds=over,
        under_odds=under,
        bdl_overlap=overlap,
    )


def _prop(**overrides: object) -> dict:
    payload = deepcopy(_load("player_prop.json"))
    market = payload["market"]
    for key in ("over_odds", "under_odds"):
        if key in overrides:
            market[key] = overrides.pop(key)
    payload.update(overrides)
    return payload


def test_main_book_line_is_the_shared_selector() -> None:
    """The live helper is select_main_line. Even vig beats a juiced alternate."""
    quotes = [
        _quote("DraftKings", "24.5", -140, 110),
        _quote("DraftKings", "25.5", -110, -110),
    ]
    assert _main_book_line(quotes) == Decimal("25.5")
    assert _main_book_line(quotes) == select_main_line(quotes)

    tied = [
        _quote("DraftKings", "26.5", -110, -110),
        _quote("DraftKings", "24.5", -110, -110),
    ]
    assert _main_book_line(tied) == Decimal("24.5")
    assert _main_book_line(tied) == select_main_line(tied)


def test_cross_book_median_matches_the_historical_helper() -> None:
    """One main line per book. A non-overlap book stays in the count and out of the line."""
    quotes = [
        _quote("DraftKings", "40.0", -250, 180),
        _quote("DraftKings", "25.5", -110, -110),
        _quote("FanDuel", "25.5", -110, -110),
        _quote("betmgm", "10.5", -110, -110, overlap=False),
    ]
    assert cross_book_median(quotes) == main_ou_median(quotes)


def test_even_book_count_push_rounds_half_up_to_a_whole_line() -> None:
    """24.5 and 25.0 average to 24.75, which half-up rounds to the push line 25.0."""
    quarter = cross_book_median(
        [
            _quote("DraftKings", "24.5", -110, -110),
            _quote("FanDuel", "25.0", -110, -110),
        ]
    )
    assert quarter.line == Decimal("25.0")
    assert quarter.line.as_tuple().exponent == -1

    three_quarters = cross_book_median(
        [
            _quote("DraftKings", "25.5", -110, -110),
            _quote("FanDuel", "26.0", -110, -110),
        ]
    )
    assert three_quarters.line == Decimal("26.0")

    exact = cross_book_median(
        [
            _quote("DraftKings", "24.5", -110, -110),
            _quote("FanDuel", "25.5", -110, -110),
        ]
    )
    assert exact.line == Decimal("25.0")


def test_median_of_no_overlap_book_is_skipped_by_the_caller_contract() -> None:
    """The shared helper still refuses a board with no overlap book."""
    with pytest.raises(InsufficientBdlOverlap):
        cross_book_median([_quote("betmgm", "25.5", -110, -110, overlap=False)])


def test_parser_keeps_the_ten_full_game_over_under_markets() -> None:
    """Each documented full-game prop type maps onto one canonical market."""
    props = []
    for prop_type, _market in FULL_GAME:
        props.append(_prop(prop_type=prop_type, line_value="1.5"))
    rows = parse_live_props(
        {"data": props, "meta": {"per_page": len(props)}},
        game_id=7001,
        tip_utc=TIP,
        snapshot_point="12h",
        available_at=NOW,
    )
    assert {(row.market, row.line) for row in rows} == {
        (market, Decimal("1.5")) for _prop_type, market in FULL_GAME
    }
    assert {row.vendor for row in rows} == {"DraftKings"}
    assert all(row.bdl_overlap for row in rows)
    assert all(row.tip_utc == TIP and row.snapshot_point == "12h" for row in rows)


def test_parser_drops_milestone_quarter_and_empty_boards() -> None:
    """Milestone and partial-game props are not rows. An empty board is not an error."""
    milestone = _load("player_prop_milestone.json")
    quarter = _prop(prop_type="points_1q", line_value="8.5")
    whole = _prop(prop_type="points", line_value="18", over_odds=-115, under_odds=-105)
    rows = parse_live_props(
        {"data": [milestone, quarter, whole], "meta": {"per_page": 3}},
        game_id=7001,
        tip_utc=TIP,
        snapshot_point="6h",
        available_at=NOW,
    )
    assert len(rows) == 1
    assert rows[0].market == "pts"
    assert rows[0].line == Decimal("18")
    assert rows[0].over_odds == -115
    assert (
        parse_live_props(
            {"data": [], "meta": {"per_page": 0}},
            game_id=7001,
            tip_utc=TIP,
            snapshot_point="12h",
            available_at=NOW,
        )
        == ()
    )
    assert (
        parse_live_props(
            {"data": None, "meta": {"per_page": 0}},
            game_id=7001,
            tip_utc=TIP,
            snapshot_point="12h",
            available_at=NOW,
        )
        == ()
    )


def test_missing_market_does_not_raise_and_duplicate_rungs_keep_the_even_price() -> None:
    """A board with only points leaves the other nine markets absent."""
    juiced = _prop(line_value="25.5", over_odds=-140, under_odds=110)
    even = _prop(line_value="25.5", over_odds=-110, under_odds=-110)
    rows = parse_live_props(
        [juiced, even],
        game_id=7001,
        tip_utc=TIP,
        snapshot_point="3h",
        available_at=NOW,
    )
    assert len(rows) == 1
    assert rows[0].over_odds == -110
    assert rows[0].under_odds == -110
    assert rows[0].market == "pts"


def test_malformed_prop_payload_raises() -> None:
    """A payload that is not the documented object or list fails before any write."""
    with pytest.raises(ValueError):
        parse_live_props(
            {"data": {"vendor": "draftkings"}},
            game_id=7001,
            tip_utc=TIP,
            snapshot_point="12h",
            available_at=NOW,
        )


def test_snapshot_batch_matches_the_dispatcher_contract() -> None:
    """The Fargate environment value is the object NEW-5 puts on the container."""
    payload = {
        "items": [
            {
                "claim_key": "claims/7001/2026-01-15T17:00:00+00:00/1h",
                "game_id": 7001,
                "point": "1h",
                "target_at": "2026-01-15T16:00:00+00:00",
                "tip_utc": "2026-01-15T17:00:00+00:00",
            }
        ]
    }
    jobs = parse_snapshot_batch(payload)
    assert jobs == (
        SnapshotJob(
            game_id=7001,
            tip_utc=TIP,
            point="1h",
            claim_key="claims/7001/2026-01-15T17:00:00+00:00/1h",
            target_at=datetime(2026, 1, 15, 16, 0, tzinfo=UTC),
        ),
    )
    with pytest.raises(ValueError):
        parse_snapshot_batch({"items": [{"point": "2h"}]})


def test_missing_batch_exits_before_opening_a_client() -> None:
    """A task with no SNAPSHOT_BATCH does not fetch props."""
    assert run_from_environment({}) == 2
