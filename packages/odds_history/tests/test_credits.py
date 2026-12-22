import pytest
from odds_history.credits import CreditGuard, CreditGuardStop


def test_allows_calls_up_to_the_cap():
    g = CreditGuard(max_credits=200)
    g.check(100)
    g.record({"x-requests-last": "100", "x-requests-remaining": "900"}, 100)
    g.check(100)  # 100 spent + 100 == 200: still allowed
    g.record({"x-requests-last": "100", "x-requests-remaining": "800"}, 100)
    assert g.spent == 200


def test_stops_before_the_call_that_would_pass_the_cap():
    g = CreditGuard(max_credits=250)
    for remaining in (900, 800):
        g.check(100)
        g.record({"x-requests-last": "100", "x-requests-remaining": str(remaining)}, 100)
    with pytest.raises(CreditGuardStop, match="max-credits"):
        g.check(100)  # 200 + 100 > 250


def test_actual_cost_from_header_beats_the_estimate():
    g = CreditGuard(max_credits=1000)
    g.check(100)
    g.record({"x-requests-last": "30", "x-requests-remaining": "970"}, 100)
    assert g.spent == 30


def test_missing_cost_header_falls_back_to_the_estimate():
    g = CreditGuard(max_credits=1000)
    g.record({}, 100)
    assert g.spent == 100


def test_stops_when_remaining_would_fall_below_the_floor():
    g = CreditGuard(max_credits=10_000, min_remaining=500)
    g.record({"x-requests-last": "100", "x-requests-remaining": "550"}, 100)
    with pytest.raises(CreditGuardStop, match="min-remaining"):
        g.check(100)  # 550 - 100 < 500


def test_stops_when_already_below_the_floor():
    g = CreditGuard(max_credits=10_000, min_remaining=500)
    g.record({"x-requests-last": "1", "x-requests-remaining": "400"}, 1)
    with pytest.raises(CreditGuardStop, match="min-remaining"):
        g.check(1)


def test_zero_cost_calls_are_always_allowed_at_the_cap():
    g = CreditGuard(max_credits=0)
    g.check(0)


def hdr(used, last, remaining=None):
    out = {"x-requests-used": str(used), "x-requests-last": str(last)}
    if remaining is not None:
        out["x-requests-remaining"] = str(remaining)
    return out


def test_spend_is_the_account_used_delta_not_the_sum_of_last():
    g = CreditGuard(max_credits=10_000)
    g.anchor(hdr(5000, 0, 95_000))
    g.record(hdr(5100, 100, 94_900), 100)
    g.record(hdr(5400, 100, 94_600), 100)  # 200 credits were billed between the two calls
    assert g.spent == 400


def test_error_responses_are_booked_even_when_the_call_has_no_result():
    g = CreditGuard(max_credits=10_000)
    g.anchor(hdr(5000, 0))
    g.observe(hdr(5100, 100))  # a billed 5xx that is then retried
    assert g.spent == 100


def test_first_response_anchors_the_run_when_there_was_no_preflight():
    g = CreditGuard(max_credits=10_000)
    g.record(hdr(900, 100), 100)
    assert g.spent == 100
    g.record(hdr(1200, 100), 100)
    assert g.spent == 400


def test_unseen_spend_counts_against_the_cap_before_the_next_call():
    g = CreditGuard(max_credits=300)
    g.anchor(hdr(0, 0))
    g.record(hdr(100, 100), 100)
    g.record(hdr(400, 100), 100)  # 300 billed since the previous call
    with pytest.raises(CreditGuardStop, match="max-credits"):
        g.check(1)


def test_account_wide_cap_uses_the_account_counter_not_this_runs_spend():
    g = CreditGuard(max_credits=None, max_account_used=1000)
    g.anchor(hdr(900, 0))
    g.check(100)  # 900 + 100 == 1000: allowed
    with pytest.raises(CreditGuardStop, match="max-account-used"):
        g.check(101)


def test_account_cap_holds_on_a_fresh_guard_after_the_anchor():
    g = CreditGuard(max_credits=None, max_account_used=1000)
    g.anchor(hdr(1000, 0))
    with pytest.raises(CreditGuardStop, match="max-account-used"):
        g.check(1)
