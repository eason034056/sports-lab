"""Second-round probes for the historical odds downloader."""

from __future__ import annotations

import httpx
import pytest
from odds_history.client import OddsClient
from odds_history.credits import CreditGuard, CreditGuardStop

PROBE_KEY = "PROBE-KEY-not-real"


def _client(handler):
    return OddsClient(
        PROBE_KEY,
        transport=httpx.MockTransport(handler),
        min_interval=0,
        sleep=lambda _seconds: None,
        max_retries=0,
    )


def test_post_reset_spend_still_stops_at_max_credits():
    """A quota reset keeps the earlier epoch and still counts usage after it."""
    guard = CreditGuard(max_credits=180)
    guard.anchor({"x-requests-used": "0", "x-requests-last": "0"})
    guard.record({"x-requests-used": "100", "x-requests-last": "100"}, 100)
    guard.record({"x-requests-used": "20", "x-requests-last": "20"}, 100)
    guard.record({"x-requests-used": "70", "x-requests-last": "50"}, 100)
    with pytest.raises(CreditGuardStop):
        guard.check(50)
    guard.record({"x-requests-used": "120", "x-requests-last": "50"}, 100)
    assert guard.spent >= 220


@pytest.mark.parametrize("raw", ["100.5", "1,000", "nope", ""])
def test_unusable_used_header_after_anchor_still_stops_at_max_credits(raw):
    """A non-integer x-requests-used after the anchor still consumes the cap."""
    guard = CreditGuard(max_credits=150)
    guard.anchor({"x-requests-used": "0"})
    guard.record({"x-requests-used": raw, "x-requests-last": "100"}, 100)
    with pytest.raises(CreditGuardStop):
        guard.check(100)


@pytest.mark.parametrize(
    "extra",
    [
        ["--start-date", "2025-07-01", "--end-date", "2025-08-01"],
        ["--start-date", "2024-01-01", "--end-date", "2024-02-01"],
        ["--start-date", "2025-07-01"],
    ],
)
def test_dates_outside_the_season_are_not_priced_as_1300_games(run_cli, extra):
    """A date range that clamps to no days is an empty season, not 1,300 games."""
    code, out, _err = run_cli("--season", "2024-25", "--dry-run", *extra)
    assert code in (0, 2)
    assert "assumed 1300" not in out
    assert "520,000" not in out


def test_dry_run_fetch_events_reads_the_counter_before_max_account_used(run_cli, fake, window):
    """--max-account-used is applied after the free /v4/sports read."""
    code, _out, _err = run_cli(
        *window,
        "--dry-run",
        "--fetch-events",
        "--max-credits",
        "100000",
        "--max-account-used",
        "50000",
    )
    assert code == 0
    assert fake.quota_calls == ["/v4/sports"]


@pytest.mark.parametrize("name", ["x-api-key", "X-API-KEY"])
def test_x_api_key_query_param_is_not_sent(name):
    """x-api-key on the query string is dropped; the header still carries the key."""
    seen: list[str] = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(200, json={"data": []})

    client = _client(handler)
    client.get("/v4/x", {name: PROBE_KEY, "date": "1"})
    assert PROBE_KEY not in seen[0]
    assert name.lower() not in seen[0]
    assert "date=1" in seen[0]


def test_huge_events_step_is_rejected_instead_of_crashing(run_cli):
    """A step of many millions of days is a clean exit, not an OverflowError."""
    code, _out, err = run_cli(
        "--season",
        "2024-25",
        "--dry-run",
        "--events-step-days",
        "10000000",
    )
    assert code in (0, 2)
    assert "Traceback" not in err
    assert "OverflowError" not in err
