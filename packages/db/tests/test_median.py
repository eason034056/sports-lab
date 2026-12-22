"""Pure tests for the main over/under median line."""

from __future__ import annotations

from decimal import Decimal

import pytest
from db.median import (
    InsufficientBdlOverlap,
    VendorQuote,
    main_ou_median,
    select_main_quote,
)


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


def test_two_sided_quote_beats_one_sided_quote() -> None:
    """A two-sided price is the vendor main line even when a one-sided price is lower."""
    chosen = select_main_quote(
        [
            _quote("dk", "22.5", -110, None),
            _quote("dk", "28.5", -130, -110),
        ]
    )
    assert chosen.line == Decimal("28.5")


def test_closest_even_vig_wins_then_lower_line_breaks_ties() -> None:
    """Balanced -110/-110 beats a juiced ladder rung. Equal vig keeps the lower line."""
    juiced_versus_even = select_main_quote(
        [
            _quote("dk", "24.5", -140, 110),
            _quote("dk", "25.5", -110, -110),
        ]
    )
    assert juiced_versus_even.line == Decimal("25.5")

    tied = select_main_quote(
        [
            _quote("dk", "26.5", -110, -110),
            _quote("dk", "24.5", -110, -110),
        ]
    )
    assert tied.line == Decimal("24.5")


def test_one_sided_fallback_uses_even_distance_then_lower_line() -> None:
    """With no two-sided quote, pick the side closest to even money, then the lower line."""
    lower = select_main_quote(
        [
            _quote("dk", "30.5", -110, None),
            _quote("dk", "22.5", -110, None),
        ]
    )
    assert lower.line == Decimal("22.5")

    closer_to_even = select_main_quote(
        [
            _quote("dk", "22.5", -110, None),
            _quote("dk", "30.5", 100, None),
        ]
    )
    assert closer_to_even.line == Decimal("30.5")


def test_median_uses_one_main_line_per_vendor_and_only_overlap_books() -> None:
    """Alternate rungs and non-overlap books do not move the median."""
    result = main_ou_median(
        [
            _quote("a", "40.0", -250, 180),
            _quote("a", "25.0", -110, -110),
            _quote("b", "25.0", -110, -110),
            _quote("c", "25.0", -110, -110),
            _quote("d", "27.0", -110, -110),
            _quote("outsider", "10.0", -110, -110, overlap=False),
        ]
    )
    assert result.line == Decimal("25.0")
    assert result.line.as_tuple().exponent == -1
    assert result.book_count == 5
    assert result.bdl_overlap_book_count == 4
    assert result.vendors == ("a", "b", "c", "d")


def test_even_count_averages_middle_pair_and_rounds_half_up_to_half_point() -> None:
    """Even book counts average the two middle lines and round ties up to the next 0.5."""
    quarter = main_ou_median(
        [
            _quote("a", "24.5", -110, -110),
            _quote("b", "25.0", -110, -110),
            _quote("c", "25.5", -110, -110),
            _quote("d", "26.0", -110, -110),
        ]
    )
    assert quarter.line == Decimal("25.5")

    three_quarters = main_ou_median(
        [
            _quote("a", "25.5", -110, -110),
            _quote("b", "26.0", -110, -110),
        ]
    )
    assert three_quarters.line == Decimal("26.0")
    assert three_quarters.line.as_tuple().exponent == -1


def test_odd_count_takes_the_middle_line() -> None:
    """An odd number of overlap books uses the middle main line."""
    result = main_ou_median(
        [
            _quote("a", "24.5", -110, -110),
            _quote("b", "25.5", -110, -110),
            _quote("c", "30.5", -110, -110),
        ]
    )
    assert result.line == Decimal("25.5")
    assert result.bdl_overlap_book_count == 3


def test_whole_number_median_keeps_one_decimal_place() -> None:
    """The average of 24.5 and 25.5 is 25.0, not a bare 25."""
    result = main_ou_median(
        [
            _quote("a", "24.5", -110, -110),
            _quote("b", "25.5", -110, -110),
        ]
    )
    assert result.line == Decimal("25.0")
    assert result.line.as_tuple().exponent == -1
    assert result.book_count == 2
    assert result.bdl_overlap_book_count == 2


def test_median_requires_at_least_one_bdl_overlap_book() -> None:
    """Zero overlap books is an error, including an empty quote list."""
    with pytest.raises(InsufficientBdlOverlap):
        main_ou_median([])
    with pytest.raises(InsufficientBdlOverlap):
        main_ou_median([_quote("dk", "25.5", -110, -110, overlap=False)])


def test_quote_without_either_price_is_rejected() -> None:
    """A rung with neither over nor under odds cannot be a main line."""
    with pytest.raises(ValueError):
        select_main_quote([_quote("dk", "25.5", None, None)])
