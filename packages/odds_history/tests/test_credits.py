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
    g.record({"x-requests-last": "100", "x-requests-remaining": "650"}, 100)
    with pytest.raises(CreditGuardStop, match="min-remaining"):
        g.check(100)  # 650 - 100 < 500


def test_stops_when_already_below_the_floor():
    g = CreditGuard(max_credits=10_000, min_remaining=500)
    g.record({"x-requests-last": "1", "x-requests-remaining": "400"}, 1)
    with pytest.raises(CreditGuardStop, match="min-remaining"):
        g.check(1)


def test_zero_cost_calls_are_always_allowed_at_the_cap():
    g = CreditGuard(max_credits=0)
    g.check(0)
