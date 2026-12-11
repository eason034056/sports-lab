"""Hard credit guard anchored on the account's own quota counter."""

from __future__ import annotations

from collections.abc import Mapping


class CreditGuardStop(Exception):
    """Raised before a call that would break a credit limit."""


def _parse_int(raw: object) -> int | None:
    """A whole number, or None when the header is missing or not an integer."""
    if isinstance(raw, bool) or raw is None:
        return None
    try:
        return int(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


class CreditGuard:
    """Tracks real account spend.

    Spend is the movement of the account's ``x-requests-used`` counter since the run was
    anchored, so billed calls the run never got a result for (retried 5xx/429, timeouts)
    still count as soon as any later response shows the counter. A counter that moves
    backwards, or a negative header, cannot shrink that total. Responses that carry no
    counter fall back to ``x-requests-last`` (or the call estimate for ``record``).
    Once a later response shows ``x-requests-used``, that counter replaces the fallback
    so the same credits are not added twice. ``--max-account-used`` refuses the next
    call when the counter is missing or not an integer.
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
        self._bad_used = False

    @property
    def spent(self) -> int:
        anchored = 0
        if self._baseline is not None and self.account_used is not None:
            anchored = self.account_used - self._baseline
            if anchored < 0:
                anchored = 0
        return anchored + self._unanchored

    def _nonnegative(self, headers: Mapping[str, str], name: str) -> int | None:
        """Header as a non-negative int. Negative and non-integer values are rejected."""
        if name not in headers:
            return None
        value = _parse_int(headers[name])
        if value is None or value < 0:
            if name == "x-requests-used" and value is not None and value < 0:
                self._bad_used = True
            return None
        return value

    def anchor(self, headers: Mapping[str, str]) -> None:
        """Start counting from the account counter shown by a free call such as /v4/sports."""
        used = self._nonnegative(headers, "x-requests-used")
        if used is not None:
            self._baseline = used
            self.account_used = used
            self._unanchored = 0
        self._see_remaining(headers)

    def check(self, estimate: int) -> None:
        """Raise CreditGuardStop if a call costing up to `estimate` is not allowed."""
        if self._bad_used:
            raise CreditGuardStop(
                "x-requests-used was negative; refusing the next call so a reset cannot "
                "refund credits already observed"
            )
        if self.max_credits is not None and self.spent + estimate > self.max_credits:
            raise CreditGuardStop(
                f"--max-credits {self.max_credits} reached: {self.spent} spent this run, "
                f"next call could cost {estimate}"
            )
        if self.max_account_used is not None and (
            self.account_used is None or self.account_used + estimate > self.max_account_used
        ):
            if self.account_used is None:
                raise CreditGuardStop(
                    f"--max-account-used {self.max_account_used} cannot be enforced: "
                    "x-requests-used is missing or not an integer"
                )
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
        used = self._nonnegative(headers, "x-requests-used")
        last = self._nonnegative(headers, "x-requests-last")
        if used is None and "x-requests-used" in headers:
            # Present but unusable (negative or not an integer): do not invent a delta.
            self._see_remaining(headers)
            return
        if used is not None:
            if self._baseline is None:
                gap = last if last is not None else max(fallback, 0)
                self._baseline = used - gap
                self.account_used = used
                self._unanchored = 0
            elif self.account_used is not None and used < self.account_used:
                # A mid-run quota reset must not refund credits this run already booked.
                pass
            else:
                self.account_used = used
                # The account counter now includes calls previously booked from a fallback.
                self._unanchored = 0
        else:
            add = fallback if last is None else last
            if add > 0:
                self._unanchored += add
        self._see_remaining(headers)

    def record(self, headers: Mapping[str, str], estimate: int) -> None:
        """Book a finished call: the real counter, else x-requests-last, else the estimate."""
        self.observe(headers, fallback=estimate)

    def _see_remaining(self, headers: Mapping[str, str]) -> None:
        if "x-requests-remaining" not in headers:
            return
        remaining = _parse_int(headers["x-requests-remaining"])
        if remaining is not None:
            self.remaining = remaining
