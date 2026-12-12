"""Parse box-score minutes and counting stats.

``min`` stays a number. A zero-minute appearance is ``Decimal('0.0000')``,
not ``None``. ``NaN``, infinities, and negative minutes are rejected.
"""

from __future__ import annotations

import math
import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

_CLOCK = re.compile(r"^(\d+):([0-5]\d)$")
_QUANT = Decimal("0.0001")


class InvalidStatError(ValueError):
    """A minute or counting stat cannot be stored."""


def parse_minutes(value: object) -> Decimal:
    """Return minutes quantized to 0.0001.

    Accepts ``"MM:SS"``, a whole-minute string, or a finite number.
    ``"0"``, ``"0:00"``, and ``0`` all return zero.
    """
    number = _as_decimal(value, clock=True, name="min")
    if number < 0:
        raise InvalidStatError("min must be a finite number that is at least 0")
    return _quantize(number)


def parse_counting(value: object, name: str) -> Decimal | None:
    """Return one counting stat, or ``None`` when the source omitted it."""
    if value is None or value == "":
        return None
    return _quantize(_as_decimal(value, clock=False, name=name))


def canonical_number(value: Decimal | None) -> str | None:
    """Format a stat so zero and ``0.0000`` hash as the same text."""
    if value is None:
        return None
    if not isinstance(value, Decimal) or not value.is_finite():
        raise InvalidStatError("stat is not finite")
    return format(_quantize(value), "f")


def _as_decimal(value: object, *, clock: bool, name: str) -> Decimal:
    if isinstance(value, bool) or value is None:
        raise InvalidStatError(f"{name} is missing")
    if isinstance(value, Decimal):
        number = value
    elif isinstance(value, int):
        number = Decimal(value)
    elif isinstance(value, float):
        if not math.isfinite(value):
            raise InvalidStatError(f"{name} is not finite")
        number = Decimal(str(value))
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            raise InvalidStatError(f"{name} is blank")
        matched = _CLOCK.match(text) if clock else None
        if matched:
            number = Decimal(matched.group(1)) + (Decimal(matched.group(2)) / Decimal(60))
        else:
            try:
                number = Decimal(text)
            except InvalidOperation:
                raise InvalidStatError(f"{name} is not a number") from None
    else:
        raise InvalidStatError(f"{name} is not a number")
    if not number.is_finite():
        raise InvalidStatError(f"{name} is not finite")
    return number


def _quantize(number: Decimal) -> Decimal:
    return number.quantize(_QUANT, rounding=ROUND_HALF_UP)
