import httpx
import pytest
from odds_history.client import ApiError, AuthError, OddsClient, RetryExhausted, mask_secrets

KEY = "SECRET-KEY-123"


def make(handler, **kw):
    sleeps: list[float] = []
    client = OddsClient(
        KEY,
        transport=httpx.MockTransport(handler),
        min_interval=kw.pop("min_interval", 0.0),
        sleep=sleeps.append,
        clock=kw.pop("clock", lambda: 0.0),
        **kw,
    )
    return client, sleeps


def ok(request):
    return httpx.Response(200, json={"data": []}, headers={"x-requests-last": "1"})


def test_key_goes_in_a_header_never_in_the_url():
    seen = []

    def handler(request):
        seen.append(request)
        return ok(request)

    client, _ = make(handler)
    client.get("/v4/historical/sports/basketball_nba/events", {"date": "2024-11-12T12:00:00Z"})
    assert seen[0].headers["x-api-key"] == KEY
    assert KEY not in str(seen[0].url)
    assert "apiKey" not in str(seen[0].url)


def test_returns_json_and_lowercased_headers():
    client, _ = make(ok)
    resp = client.get("/v4/x", {})
    assert resp.json == {"data": []}
    assert resp.headers["x-requests-last"] == "1"


def test_retries_429_then_succeeds_with_backoff():
    codes = iter([429, 429, 200])

    def handler(request):
        code = next(codes)
        return httpx.Response(code, json={"data": []})

    client, sleeps = make(handler, backoff_base=2.0)
    assert client.get("/v4/x", {}).json == {"data": []}
    assert sleeps == [2.0, 4.0]


def test_retries_5xx_and_honours_retry_after():
    codes = iter([503, 200])

    def handler(request):
        if next(codes) == 503:
            return httpx.Response(503, headers={"Retry-After": "7"})
        return httpx.Response(200, json={})

    client, sleeps = make(handler)
    client.get("/v4/x", {})
    assert sleeps == [7.0]


def test_retries_are_bounded():
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(500)

    client, _ = make(handler, max_retries=3)
    with pytest.raises(RetryExhausted):
        client.get("/v4/x", {})
    assert len(calls) == 4  # first try + 3 retries


def test_transport_errors_are_retried():
    state = {"n": 0}

    def handler(request):
        state["n"] += 1
        if state["n"] == 1:
            raise httpx.ConnectError("down")
        return httpx.Response(200, json={})

    client, _ = make(handler)
    client.get("/v4/x", {})
    assert state["n"] == 2


@pytest.mark.parametrize("status", [401, 403])
def test_auth_failures_are_fatal_and_not_retried(status):
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(status, json={"message": "nope"})

    client, _ = make(handler)
    with pytest.raises(AuthError):
        client.get("/v4/x", {})
    assert len(calls) == 1


def test_other_4xx_raise_api_error_without_retry():
    client, _ = make(lambda r: httpx.Response(422, json={"message": "bad"}))
    with pytest.raises(ApiError) as exc:
        client.get("/v4/x", {})
    assert exc.value.status == 422


def test_errors_never_contain_the_key():
    def handler(request):
        return httpx.Response(401, json={"message": f"bad apiKey={KEY} and {KEY}"})

    client, _ = make(handler)
    with pytest.raises(AuthError) as exc:
        client.get("/v4/x", {})
    assert KEY not in str(exc.value)


def test_mask_secrets_masks_query_param_and_literal_key():
    text = f"GET https://h/v4/x?apiKey={KEY}&date=1 failed; key {KEY}"
    masked = mask_secrets(text, KEY)
    assert KEY not in masked
    assert "apiKey=***" in masked
    assert "date=1" in masked


def test_polite_rate_limit_spaces_requests():
    now = {"t": 100.0}
    client, sleeps = make(ok, min_interval=1.0, clock=lambda: now["t"])
    client.get("/v4/x", {})
    now["t"] += 0.25
    client.get("/v4/x", {})
    assert sleeps == [pytest.approx(0.75)]


def test_every_failed_response_reports_its_quota_headers_even_when_retried():
    seen = []
    codes = iter([500, 429, 404])

    def handler(request):
        code = next(codes)
        headers = {"X-Requests-Used": str(code), "x-requests-last": "100"}
        return httpx.Response(code, json={"message": "x"}, headers=headers)

    client, _ = make(handler, on_error_response=seen.append)
    with pytest.raises(ApiError):
        client.get("/v4/x", {})
    assert [h["x-requests-used"] for h in seen] == ["500", "429", "404"]
    assert all(h["x-requests-last"] == "100" for h in seen)


def test_success_is_not_reported_to_the_error_callback():
    seen = []
    client, _ = make(ok, on_error_response=seen.append)
    client.get("/v4/x", {})
    assert seen == []


def test_auth_failures_are_reported_before_raising():
    seen = []

    def handler(request):
        return httpx.Response(401, json={"message": "bad"}, headers={"x-requests-used": "7"})

    client, _ = make(handler, on_error_response=seen.append)
    with pytest.raises(AuthError):
        client.get("/v4/x", {})
    assert len(seen) == 1
    assert seen[0]["x-requests-used"] == "7"
