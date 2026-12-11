"""Hard credit guard driven by the quota headers."""

from __future__ import annotations

from collections.abc import Mapping


class CreditGuardStop(Exception):
    """Raised before a call that would break a credit limit."""


def _int(headers: Mapping[str, str], name: str) -> int | None:
    try:
        return int(headers[name])
    except (KeyError, ValueError, TypeError):
        return None


class CreditGuard:
    def __init__(self, max_credits: int | None, min_remaining: int = 0):
        self.max_credits = max_credits
        self.min_remaining = min_remaining
        self.spent = 0
        self.remaining: int | None = None

    def check(self, estimate: int) -> None:
        """Raise CreditGuardStop if a call costing up to `estimate` is not allowed."""
        if self.max_credits is not None and self.spent + estimate > self.max_credits:
            raise CreditGuardStop(
                f"--max-credits {self.max_credits} reached: {self.spent} spent this run, "
                f"next call could cost {estimate}"
            )
        if self.remaining is not None and self.remaining - estimate < self.min_remaining:
            raise CreditGuardStop(
                f"--min-remaining {self.min_remaining} would be crossed: "
                f"{self.remaining} remaining, next call could cost {estimate}"
            )

    def record(self, headers: Mapping[str, str], estimate: int) -> None:
        """Book the real cost (x-requests-last) of a finished call, else the estimate."""
        last = _int(headers, "x-requests-last")
        self.spent += estimate if last is None else last
        remaining = _int(headers, "x-requests-remaining")
        if remaining is not None:
            self.remaining = remaining
