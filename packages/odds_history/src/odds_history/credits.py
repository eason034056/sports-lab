"""Hard credit guard anchored on the account's own quota counter."""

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
    """Tracks real account spend.

    Spend is the movement of the account's ``x-requests-used`` counter since the run was
    anchored, so billed calls the run never got a result for (retried 5xx/429, timeouts)
    still count as soon as any later response shows the counter. Responses that carry no
    counter fall back to ``x-requests-last`` (or the call estimate for ``record``).
    """

    def __init__(
        self,
        max_credits: int | None,
        min_remaining: int = 0,
        max_account_used: int | None = None,
    ):
        self.max_credits = max_credits
        self.min_remaining = min_remaining
        self.max_account_used = max_account_used
        self.remaining: int | None = None
        self.account_used: int | None = None
        self._baseline: int | None = None
        self._unanchored = 0

    @property
    def spent(self) -> int:
        anchored = 0
        if self._baseline is not None and self.account_used is not None:
            anchored = self.account_used - self._baseline
        return anchored + self._unanchored

    def anchor(self, headers: Mapping[str, str]) -> None:
        """Start counting from the account counter shown by a free call such as /v4/sports."""
        used = _int(headers, "x-requests-used")
        if used is not None:
            self._baseline = used
            self.account_used = used
        self._see_remaining(headers)

    def check(self, estimate: int) -> None:
        """Raise CreditGuardStop if a call costing up to `estimate` is not allowed."""
        if self.max_credits is not None and self.spent + estimate > self.max_credits:
            raise CreditGuardStop(
                f"--max-credits {self.max_credits} reached: {self.spent} spent this run, "
                f"next call could cost {estimate}"
            )
        if (
            self.max_account_used is not None
            and self.account_used is not None
            and self.account_used + estimate > self.max_account_used
        ):
            raise CreditGuardStop(
                f"--max-account-used {self.max_account_used} would be crossed: "
                f"account used {self.account_used}, next call could cost {estimate}"
            )
        if self.remaining is not None and self.remaining - estimate < self.min_remaining:
            raise CreditGuardStop(
                f"--min-remaining {self.min_remaining} would be crossed: "
                f"{self.remaining} remaining, next call could cost {estimate}"
            )

    def observe(self, headers: Mapping[str, str], fallback: int = 0) -> None:
        """Book any response, finished call or not. `fallback` is used if it shows no cost."""
        used = _int(headers, "x-requests-used")
        last = _int(headers, "x-requests-last")
        if used is not None:
            if self._baseline is None:
                self._baseline = used - (last or 0)
            self.account_used = used
        else:
            self._unanchored += fallback if last is None else last
        self._see_remaining(headers)

    def record(self, headers: Mapping[str, str], estimate: int) -> None:
        """Book a finished call: the real counter, else x-requests-last, else the estimate."""
        self.observe(headers, fallback=estimate)

    def _see_remaining(self, headers: Mapping[str, str]) -> None:
        remaining = _int(headers, "x-requests-remaining")
        if remaining is not None:
            self.remaining = remaining
