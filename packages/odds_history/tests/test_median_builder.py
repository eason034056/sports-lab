"""Historical medians use db.median and only the nine BDL-overlap books."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from db.median import InsufficientBdlOverlap, VendorQuote, main_ou_median
from odds_history.importer import PropLineObservation
from odds_history.median_builder import build_historical_medians, median_for_observations

SEEN = datetime(2024, 11, 12, 11, 57, 20, tzinfo=UTC)
TIP = datetime(2024, 11, 13, 0, 0, tzinfo=UTC)


def _obs(
    vendor: str,
    line: str,
    *,
    overlap: bool,
    market: str = "pts",
    over: int | None = -110,
    under: int | None = -110,
    player_id: int | None = 10,
    game_id: int = 100,
    point: str = "12h",
    key: str | None = None,
) -> PropLineObservation:
    return PropLineObservation(
        season="2024-25",
        event_id="evt1",
        snapshot_point=point,
        market=market,
        vendor=vendor,
        vendor_key=key or vendor.lower(),
        player_name="Jayson Tatum",
        line=Decimal(line),
        over_odds=over,
        under_odds=under,
        available_at=SEEN,
        observed_at=SEEN,
        bdl_overlap=overlap,
        bookmaker_updated_at=None,
        game_id=game_id,
        player_id=player_id,
        home_team="Boston Celtics",
        away_team="New York Knicks",
        commence_time=TIP,
    )


def test_one_overlap_book_is_enough_and_non_overlap_stays_in_the_count() -> None:
    """BetMGM must not move the line. A single DraftKings quote still produces a median."""
    rows = [
        _obs("DraftKings", "25.5", overlap=True, key="draftkings"),
        _obs("BetMGM", "10.5", overlap=False, key="betmgm"),
    ]
    result = median_for_observations(rows)
    expected = main_ou_median(
        [
            VendorQuote("DraftKings", Decimal("25.5"), -110, -110, True),
            VendorQuote("BetMGM", Decimal("10.5"), -110, -110, False),
        ]
    )
    assert result == expected
    assert result.line == Decimal("25.5")
    assert result.book_count == 2
    assert result.bdl_overlap_book_count == 1
    assert result.vendors == ("DraftKings",)


def test_even_count_average_rounds_half_up_to_the_next_half_point() -> None:
    """24.5 and 25.0 average to 24.75, which rounds half up to 25.0."""
    result = median_for_observations(
        [
            _obs("DraftKings", "24.5", overlap=True, key="draftkings"),
            _obs("FanDuel", "25.0", overlap=True, key="fanduel"),
            _obs("BetMGM", "40.5", overlap=False, key="betmgm"),
        ]
    )
    assert result.line == Decimal("25.0")
    assert result.line.as_tuple().exponent == -1
    assert result.bdl_overlap_book_count == 2
    assert result.book_count == 3


def test_caesars_aliases_are_one_vendor() -> None:
    """williamhill_us and caesars are both Caesars, so they share one main line."""
    result = median_for_observations(
        [
            _obs("Caesars", "22.5", overlap=True, key="williamhill_us"),
            _obs("Caesars", "28.5", overlap=True, key="caesars"),
            _obs("FanDuel", "22.5", overlap=True, key="fanduel"),
        ]
    )
    direct = main_ou_median(
        [
            VendorQuote("Caesars", Decimal("22.5"), -110, -110, True),
            VendorQuote("Caesars", Decimal("28.5"), -110, -110, True),
            VendorQuote("FanDuel", Decimal("22.5"), -110, -110, True),
        ]
    )
    assert result == direct
    assert result.line == Decimal("22.5")
    assert result.bdl_overlap_book_count == 2


def test_only_non_overlap_books_do_not_invent_a_median() -> None:
    with pytest.raises(InsufficientBdlOverlap):
        median_for_observations([_obs("BetMGM", "25.5", overlap=False, key="betmgm")])


def test_build_groups_by_player_market_and_point_and_skips_unmapped_rows() -> None:
    """Two snapshot points are two medians. A row without a player id is left out."""
    medians = build_historical_medians(
        [
            _obs("DraftKings", "25.5", overlap=True),
            _obs("FanDuel", "26.5", overlap=True, key="fanduel"),
            _obs("DraftKings", "3.5", overlap=True, market="fg3m"),
            _obs("DraftKings", "99.5", overlap=True, point="6h"),
            _obs("DraftKings", "1.5", overlap=True, player_id=None),
        ]
    )
    by_key = {(row.market, row.snapshot_point): row for row in medians}
    assert set(by_key) == {("pts", "12h"), ("fg3m", "12h"), ("pts", "6h")}
    assert by_key[("pts", "12h")].line == Decimal("26.0")
    assert by_key[("pts", "12h")].tip_utc == TIP
    assert by_key[("pts", "12h")].available_at == SEEN
    assert by_key[("pts", "12h")].book_count == 2
    assert by_key[("pts", "12h")].vendors == ("DraftKings", "FanDuel")
