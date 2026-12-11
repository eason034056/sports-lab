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
    backwards starts a new epoch: credits already observed stay banked, and usage after
    the reset is added on top. A negative or non-integer ``x-requests-used`` is booked
    from ``x-requests-last`` (or the call estimate) and the next check fails closed.
    Responses that carry no counter fall back to ``x-requests-last`` (or the call
    estimate for ``record``). Once a later response shows a usable ``x-requests-used``,
    that counter replaces the fallback so the same credits are not added twice.
    ``--max-account-used`` refuses the next call when the counter is missing or not an
    integer.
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
        self._banked_spent = 0
        self._bad_used = False

    @property
    def spent(self) -> int:
        anchored = 0
        if self._baseline is not None and self.account_used is not None:
            anchored = self.account_used - self._baseline
            if anchored < 0:
                anchored = 0
        return self._banked_spent + anchored + self._unanchored

    def _raw_header(self, headers: Mapping[str, str], name: str) -> tuple[bool, object]:
        """Case-insensitive header lookup. The bool is whether the name was present."""
        target = name.lower()
        for key, value in headers.items():
            if key.lower() == target:
                return True, value
        return False, None

    def _nonnegative(self, headers: Mapping[str, str], name: str) -> int | None:
        """Header as a non-negative int. Negative and non-integer values are rejected."""
        present, raw = self._raw_header(headers, name)
        if not present:
            return None
        value = _parse_int(raw)
        if value is None or value < 0:
            if name == "x-requests-used":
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
                "x-requests-used was negative or not an integer; refusing the next call"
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
        present, _raw = self._raw_header(headers, "x-requests-used")
        used = self._nonnegative(headers, "x-requests-used")
        last = self._nonnegative(headers, "x-requests-last")
        if present and used is None:
            # Present but unusable: book this call, and fail the next check closed.
            self._add_unanchored(fallback if last is None else last)
            self._see_remaining(headers)
            return
        if used is not None:
            if self._baseline is None:
                gap = last if last is not None else max(fallback, 0)
                self._baseline = used - gap
                self.account_used = used
                self._unanchored = 0
            elif self.account_used is not None and used < self.account_used:
                # Quota reset: keep the pre-reset epoch, then count the new counter.
                epoch = self.account_used - self._baseline
                if epoch < 0:
                    epoch = 0
                self._banked_spent += epoch + self._unanchored
                self._unanchored = 0
                self._baseline = 0
                self.account_used = used
            else:
                self.account_used = used
                # The account counter now includes calls previously booked from a fallback.
                self._unanchored = 0
        else:
            self._add_unanchored(fallback if last is None else last)
        self._see_remaining(headers)

    def _add_unanchored(self, amount: int) -> None:
        if amount > 0:
            self._unanchored += amount

    def record(self, headers: Mapping[str, str], estimate: int) -> None:
        """Book a finished call: the real counter, else x-requests-last, else the estimate."""
        self.observe(headers, fallback=estimate)

    def _see_remaining(self, headers: Mapping[str, str]) -> None:
        present, raw = self._raw_header(headers, "x-requests-remaining")
        if not present:
            return
        remaining = _parse_int(raw)
        if remaining is not None:
            self.remaining = remaining
