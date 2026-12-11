"""Main over/under line selection and the median across BDL-overlap books.

Call ``main_ou_median`` with one ``VendorQuote`` per ladder rung. It returns
the single number to store in ``odds_median.line``.

For each vendor the main rung is chosen in this order:

1. Ignore a rung with no price or with American odds inside (-100, 100).
   If another rung for that vendor is usable, the bad rung does not abort
   the vendor. A non-overlap vendor with no usable rung is left out.
2. Prefer a quote that has both an over price and an under price.
3. Among those, prefer the quote closest to even money after removing vig.
   ``p_over = implied_over / (implied_over + implied_under)``, and the score
   is ``abs(p_over - 0.5)``. A one-sided quote, used only when the vendor
   has no two-sided quote, is scored by how far its one price sits from 0.5.
4. If those scores tie, keep the lower line.
5. If the line also ties, keep the rung flagged ``bdl_overlap``.

The median then uses only vendors flagged ``bdl_overlap``. An even count
averages the two middle lines. The result is rounded to the nearest 0.5,
and a tie at .25 or .75 rounds half up. Whole numbers keep one decimal
place, so 25 stays ``Decimal('25.0')``. A non-finite line raises
``ValueError``.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction


class InsufficientBdlOverlap(ValueError):
    """Raised when no BDL-overlap book can contribute a main line."""


@dataclass(frozen=True)
class VendorQuote:
    """One ladder rung from one sportsbook.

    ``over_odds`` and ``under_odds`` are American odds. Either side may be
    missing. ``bdl_overlap`` is true when this book is in the BDL overlap set.
    ``line`` is the points total for this rung, such as ``Decimal('25.5')``.
    """

    vendor: str
    line: Decimal
    over_odds: int | None
    under_odds: int | None
    bdl_overlap: bool


@dataclass(frozen=True)
class MainOuMedian:
    """The median main line and the book counts that produced it.

    ``line`` is the value to store. ``book_count`` counts every vendor that
    had a quote. ``bdl_overlap_book_count`` counts the vendors that entered
    the median. ``vendors`` is those overlap names, sorted.
    """

    line: Decimal
    book_count: int
    bdl_overlap_book_count: int
    vendors: tuple[str, ...]


def _require_finite_line(line: Decimal) -> None:
    """Reject NaN and either infinity. A points total has to be a real number."""
    if not isinstance(line, Decimal) or not line.is_finite():
        raise ValueError("line must be a finite number")


def _implied_fraction(american: int) -> Fraction:
    """Return the exact implied probability of one legal American price.

    Negative prices use ``abs(price) / (abs(price) + 100)``. Positive prices
    use ``100 / (price + 100)``. The result is a ``Fraction`` so a balanced
    pair such as ``-110/-110`` is exactly one half, with no rounding leftover.
    """
    if american == 0:
        raise ValueError("american odds of 0 are undefined")
    if abs(american) < 100:
        raise ValueError("american odds must be at or outside 100")
    if american < 0:
        magnitude = -american
        return Fraction(magnitude, magnitude + 100)
    return Fraction(100, american + 100)


def american_implied_probability(american: int) -> Decimal:
    """Convert a legal American price to its implied probability.

    Legal prices are at or outside 100. The value is the same ratio as
    ``_implied_fraction``, written as a ``Decimal`` for callers that compare
    it with ``Decimal`` division. Zero is undefined. Every other price whose
    absolute value is below 100 is rejected.
    """
    ratio = _implied_fraction(american)
    return Decimal(ratio.numerator) / Decimal(ratio.denominator)


def even_vig_distance(quote: VendorQuote) -> Fraction:
    """Score how far a quote sits from even money after removing vig.

    Two-sided quotes normalize ``p_over = implied_over / (implied_over +
    implied_under)`` with exact fractions and return ``abs(p_over - 1/2)``.
    Equal prices on both sides score ``0`` exactly, including ``-110/-110``
    and ``-10000/-10000``. One-sided quotes score the distance of the present
    side from one half. A quote with neither price raises ``ValueError``.
    """
    if quote.over_odds is not None and quote.under_odds is not None:
        over = _implied_fraction(quote.over_odds)
        under = _implied_fraction(quote.under_odds)
        total = over + under
        if total == 0:
            raise ValueError("implied probabilities sum to zero")
        return abs((over / total) - Fraction(1, 2))
    present = quote.over_odds if quote.over_odds is not None else quote.under_odds
    if present is None:
        raise ValueError("quote needs over_odds or under_odds")
    return abs(_implied_fraction(present) - Fraction(1, 2))


def _is_priced(quote: VendorQuote) -> bool:
    """True when the rung has a legal price. Illegal odds and a missing price are false."""
    try:
        even_vig_distance(quote)
    except ValueError:
        return False
    return True


def select_main_quote(quotes: Sequence[VendorQuote]) -> VendorQuote:
    """Pick one vendor's main rung.

    Pass every rung for a single vendor. Rungs with no legal price are
    ignored when the vendor has another usable rung. Two-sided rungs are
    considered first. The winner is the closest to even money after de-vig,
    then the lower line, then a rung flagged ``bdl_overlap``.
    """
    if not quotes:
        raise ValueError("vendor has no quotes")
    for quote in quotes:
        _require_finite_line(quote.line)
    priced = [quote for quote in quotes if _is_priced(quote)]
    if not priced:
        raise ValueError("quote needs over_odds or under_odds")
    two_sided = [
        quote for quote in priced if quote.over_odds is not None and quote.under_odds is not None
    ]
    pool = two_sided or priced
    return min(
        pool,
        key=lambda quote: (
            even_vig_distance(quote),
            quote.line,
            0 if quote.bdl_overlap else 1,
        ),
    )


def select_main_line(quotes: Sequence[VendorQuote]) -> Decimal:
    """Return ``select_main_quote(quotes).line``."""
    return select_main_quote(quotes).line


def round_half_up_to_half_point(value: Decimal) -> Decimal:
    """Round ``value`` to the nearest 0.5.

    A result that lands halfway between two half-point ticks rounds away
    from zero (half up for positive totals). The returned ``Decimal`` always
    has exponent -1, so a whole number is written ``25.0``.
    """
    number = value if isinstance(value, Decimal) else Decimal(value)
    doubled = (number * 2).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return (doubled / 2).quantize(Decimal("0.1"))


def _median(lines: Sequence[Decimal]) -> Decimal:
    """Return the statistical median. An even count averages the two middle values."""
    ordered = sorted(lines)
    count = len(ordered)
    if count == 0:
        raise ValueError("median of an empty list is undefined")
    middle = count // 2
    if count % 2 == 1:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / Decimal(2)


def main_ou_median(quotes: Sequence[VendorQuote]) -> MainOuMedian:
    """Select one main line per vendor and median the BDL-overlap books.

    ``book_count`` counts vendors that produced a main line, including
    vendors outside the overlap set. A non-overlap vendor with no usable
    price is omitted and does not abort the median. ``bdl_overlap_book_count``
    counts the vendors whose selected rung has ``bdl_overlap`` true. That
    count must be at least 1. Callers store ``line``, both counts, and
    ``vendors`` on ``odds_median``.
    """
    if not quotes:
        raise InsufficientBdlOverlap("main over/under median needs at least 1 BDL-overlap book")
    for quote in quotes:
        _require_finite_line(quote.line)
    grouped: dict[str, list[VendorQuote]] = {}
    for quote in quotes:
        grouped.setdefault(quote.vendor, []).append(quote)
    selected: list[VendorQuote] = []
    for group in grouped.values():
        try:
            selected.append(select_main_quote(group))
        except ValueError:
            if any(quote.bdl_overlap for quote in group):
                raise
    overlap = [quote for quote in selected if quote.bdl_overlap]
    if not overlap:
        raise InsufficientBdlOverlap("main over/under median needs at least 1 BDL-overlap book")
    line = round_half_up_to_half_point(_median([quote.line for quote in overlap]))
    vendors = tuple(sorted(quote.vendor for quote in overlap))
    return MainOuMedian(
        line=line,
        book_count=len(selected),
        bdl_overlap_book_count=len(overlap),
        vendors=vendors,
    )
