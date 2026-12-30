"""Bookmaker quotes for tests."""

from __future__ import annotations

from decimal import Decimal

from db.median import VendorQuote

EVEN = (-110, -110)


def quote(vendor: str, line: float, over: int | None, under: int | None) -> VendorQuote:
    return VendorQuote(vendor, Decimal(str(line)), over, under, bdl_overlap=True)
