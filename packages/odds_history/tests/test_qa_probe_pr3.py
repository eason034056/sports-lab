"""Independent probes for the historical odds downloader.

Each test states a behavior the downloader must keep.
"""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from conftest import KEY
from odds_history import config, storage
from odds_history.client import AuthError, OddsClient, RetryExhausted
from odds_history.config import MARKETS, REGIONS, call_cost
from odds_history.credits import CreditGuard, CreditGuardStop
from odds_history.downloader import HEADER_KEYS, download_events
from odds_history.events import Event, _events_from, window_end, window_starts
from odds_history.points import offset_points

PROBE_KEY = "PROBE-KEY-not-real"
NOW = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)
LO = datetime(2024, 11, 12, tzinfo=UTC)
HI = datetime(2024, 11, 14, tzinfo=UTC)


def _client(handler, *, guard=None, max_retries=4, on_error=None):
    return OddsClient(
        PROBE_KEY,
        transport=httpx.MockTransport(handler),
        min_interval=0,
        sleep=lambda _seconds: None,
        max_retries=max_retries,
        on_error_response=guard.observe if guard is not None else on_error,
    )


def _window_covers(season: str, tip: datetime) -> bool:
    start, end = config.SEASONS[season]
    for query in window_starts(start, end, 1):
        if query <= tip <= window_end(query, 1):
            return True
    return False


def _valid_snapshot(event_id: str = "evt") -> dict:
    return {
        "schema_version": 1,
        "event_id": event_id,
        "visible_time": "2024-11-12T12:00:00Z",
        "body": {"timestamp": "2024-11-12T12:00:00Z", "data": {"id": event_id}},
    }


def test_existing_suite_loads_odds_api_mocks_from_synthetic_fixtures():
    """External API stand-ins must be JSON files, not inline response dicts."""
    tests = Path(__file__).resolve().parent
    conftest = (tests / "conftest.py").read_text(encoding="utf-8")
    assert "sport_key" not in conftest
    assert "bookmakers" not in conftest
    assert "def _event" not in conftest
    assert "x-requests-remaining" not in conftest


def test_billed_retries_stop_once_the_account_counter_passes_the_cap(run_cli, fake, window):
    """A 429 that already billed the cap must not be followed by more billed attempts."""
    fake.bill_failures = 100
    fake.failure_headers = True
    fake.fail_next = [429, 429, 429]
    run_cli(*window, "--max-credits", "100", "--limit-games", "1")
    assert fake.used <= 100


def test_decreasing_account_counter_cannot_refund_this_run():
    """A quota reset must not make this run look cheaper than credits already observed."""
    guard = CreditGuard(max_credits=150)
    guard.anchor({"x-requests-used": "0", "x-requests-last": "0"})
    guard.record({"x-requests-used": "100", "x-requests-last": "100"}, 100)
    guard.record({"x-requests-used": "40", "x-requests-last": "100"}, 100)
    assert guard.spent >= 100
    with pytest.raises(CreditGuardStop):
        guard.check(100)


def test_negative_quota_headers_cannot_create_budget():
    """A negative quota header must not authorize a call that exceeds --max-credits."""
    guard = CreditGuard(max_credits=10)
    guard.anchor({"x-requests-used": "0"})
    guard.observe({"x-requests-last": "-1000"})
    assert guard.spent >= 0
    with pytest.raises(CreditGuardStop):
        guard.check(100)

    reset = CreditGuard(max_credits=10)
    reset.anchor({"x-requests-used": "100"})
    reset.observe({"x-requests-used": "-50", "x-requests-last": "1"})
    assert reset.spent >= 0
    with pytest.raises(CreditGuardStop):
        reset.check(1)


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"x-requests-used": "nope"},
        {"x-requests-used": "100.5"},
        {"x-requests-last": "10"},
    ],
)
def test_account_cap_fails_closed_when_the_counter_is_unusable(headers):
    """Without a numeric account counter the account cap must refuse the call."""
    guard = CreditGuard(max_credits=10_000, max_account_used=100)
    guard.anchor(headers)
    guard.observe(headers)
    with pytest.raises(CreditGuardStop):
        guard.check(1)


def test_first_used_header_without_last_still_counts_the_call():
    """Missing x-requests-last on an unanchored response must not drop that call."""
    guard = CreditGuard(max_credits=150)
    guard.check(100)
    guard.record({"x-requests-used": "500"}, 100)
    assert guard.spent >= 100
    with pytest.raises(CreditGuardStop):
        guard.check(100)


def test_headerless_http_errors_fall_back_to_the_call_estimate(tmp_path):
    """A billed error with no quota headers must still consume the call estimate."""
    guard = CreditGuard(max_credits=10_000)
    guard.anchor({"x-requests-used": "0", "x-requests-last": "0"})

    def handler(_request):
        return httpx.Response(429, json={"message": "slow"})

    client = _client(handler, guard=guard, max_retries=0)
    event = Event("evt0001", datetime(2024, 11, 13, tzinfo=UTC))
    with pytest.raises(RetryExhausted):
        download_events(client, guard, tmp_path, "2024-25", [event], lambda: NOW)
    assert guard.spent >= call_cost(MARKETS, REGIONS)


@pytest.mark.parametrize("exc_type", [httpx.ConnectError, httpx.ReadTimeout])
def test_transport_errors_are_handed_to_the_credit_guard(exc_type):
    """Every failed attempt, including a timeout, must be visible to the guard."""
    seen: list[dict] = []

    def handler(_request):
        raise exc_type("down")

    client = _client(handler, max_retries=2, on_error=seen.append)
    with pytest.raises(RetryExhausted):
        client.get("/v4/x", {})
    assert len(seen) == 3


@pytest.mark.parametrize(
    "event_id",
    ["..", "../..", "../../..", "/tmp/pwned-event", "a/../../b"],
)
def test_event_id_cannot_escape_the_season_directory(tmp_path, event_id):
    """Snapshot paths must stay under out/sport/season for any event id."""
    path = storage.snapshot_path(tmp_path, "basketball_nba", "2024-25", event_id, "T-1h")
    season_root = tmp_path / "basketball_nba" / "2024-25"
    assert path.resolve().is_relative_to(season_root.resolve())


def test_event_id_dotdot_cannot_retarget_the_odds_url(tmp_path):
    """An event id of ../secret must not be requested as .../secret/odds."""
    seen: list[str] = []

    def handler(request):
        seen.append(request.url.path)
        return httpx.Response(404, json={"message": "missing"})

    client = _client(handler, max_retries=0)
    guard = CreditGuard(max_credits=10_000)
    guard.anchor({"x-requests-used": "0", "x-requests-last": "0"})
    download_events(
        client,
        guard,
        tmp_path,
        "2024-25",
        [Event("../secret", datetime(2024, 11, 13, tzinfo=UTC))],
        lambda: NOW,
        points=lambda ev: offset_points(ev, (12,)),
    )
    assert seen == [] or all(".." in path or "%2E%2E" in path for path in seen)


def test_nonpositive_events_step_is_rejected():
    """--events-step-days must be a positive integer before any window is built."""
    script = """
from datetime import date
from odds_history.events import window_starts
for step in (0, -1):
    try:
        window_starts(date(2024, 11, 12), date(2024, 11, 13), step)
    except ValueError:
        print(f"{step} rejected")
    except Exception as exc:
        print(f"{step} {type(exc).__name__}")
    else:
        print(f"{step} returned")
"""
    try:
        proc = subprocess.run(
            [sys.executable, "-c", script],
            check=False,
            capture_output=True,
            text=True,
            timeout=3,
        )
    except subprocess.TimeoutExpired:
        pytest.fail("window_starts hung for a non-positive step")
    assert proc.returncode == 0
    assert "0 rejected" in proc.stdout
    assert "-1 rejected" in proc.stdout


def test_missing_used_then_later_used_does_not_double_count():
    """Spend must equal the account-counter delta, not delta plus a fallback."""
    guard = CreditGuard(max_credits=10_000)
    guard.anchor({"x-requests-used": "1000", "x-requests-last": "0"})
    guard.observe({"x-requests-last": "100"})
    guard.record({"x-requests-used": "1200", "x-requests-last": "100"}, 100)
    assert guard.spent == guard.account_used - guard._baseline


def test_dry_run_fetch_events_without_max_credits_makes_no_calls(run_cli, fake):
    """A dry run must not hit the network unless a credit cap was provided."""
    code, _out, _err = run_cli(
        "--season",
        "2024-25",
        "--start-date",
        "2024-11-12",
        "--end-date",
        "2024-11-13",
        "--dry-run",
        "--fetch-events",
    )
    assert fake.event_calls == []
    assert fake.odds_calls == []
    assert code == 2


def test_partial_event_cache_is_not_treated_as_complete(run_cli, fake, tmp_path):
    """--fetch-events must request windows that are not already cached."""
    day = window_starts(date(2024, 11, 12), date(2024, 11, 13), 1)[0].date().isoformat()
    cache = storage.events_cache_path(tmp_path, "basketball_nba", "2024-25", day, 1)
    storage.write_json_atomic(
        cache,
        {
            "schema_version": 1,
            "body": {
                "timestamp": "2024-11-12T12:00:00Z",
                "data": [
                    {
                        "id": "cached1",
                        "sport_key": "basketball_nba",
                        "commence_time": "2024-11-12T18:00:00Z",
                    }
                ],
            },
        },
    )
    run_cli(
        "--season",
        "2024-25",
        "--start-date",
        "2024-11-12",
        "--end-date",
        "2024-11-13",
        "--dry-run",
        "--fetch-events",
        "--max-credits",
        "100",
    )
    assert fake.event_calls


def test_empty_discovery_is_not_priced_as_1300_games(run_cli, fake):
    """Zero discovered games must estimate zero snapshots, not a full season."""
    fake.games = []
    _code, out, _err = run_cli(
        "--season",
        "2024-25",
        "--start-date",
        "2024-11-12",
        "--end-date",
        "2024-11-13",
        "--dry-run",
        "--fetch-events",
        "--max-credits",
        "10",
    )
    assert "assumed 1300" not in out


def test_inverted_date_range_is_rejected(run_cli):
    """A reversed date range must be a usage error, not an assumed full season."""
    code, out, _err = run_cli(
        "--season",
        "2024-25",
        "--start-date",
        "2024-12-02",
        "--end-date",
        "2024-12-01",
        "--dry-run",
    )
    assert code == 2
    assert "assumed 1300" not in out


def test_events_without_sport_key_are_dropped():
    """Rows that do not say basketball_nba must not be downloaded."""
    body = {"data": [{"id": "x", "commence_time": "2024-11-13T00:00:00Z"}]}
    assert _events_from(body, LO, HI) == []


def test_malformed_event_row_does_not_abort_discovery():
    """A bad row must be skipped so the rest of the window can still be used."""
    body = {
        "data": [
            {"id": "bad", "sport_key": "basketball_nba"},
            {
                "id": "good",
                "sport_key": "basketball_nba",
                "commence_time": "2024-11-13T00:00:00Z",
            },
        ]
    }
    assert [event.id for event in _events_from(body, LO, HI)] == ["good"]


def test_naive_commence_time_is_treated_as_utc():
    """Naive API timestamps must be read as UTC instead of aborting the window."""
    body = {
        "data": [
            {
                "id": "naive",
                "sport_key": "basketball_nba",
                "commence_time": "2024-11-13T00:00:00",
            }
        ]
    }
    found = _events_from(body, LO, HI)
    assert [event.id for event in found] == ["naive"]
    assert found[0].commence_time.tzinfo is not None


def test_client_never_puts_the_api_key_on_the_query_string():
    """A caller-supplied apiKey param must not be sent, logged, or stored in the URL."""
    seen: list[str] = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(200, json={"data": []})

    client = _client(handler, max_retries=0)
    client.get("/v4/x", {"apiKey": PROBE_KEY, "api_key": PROBE_KEY, "date": "1"})
    assert "apiKey" not in seen[0]
    assert "api_key" not in seen[0]
    assert PROBE_KEY not in seen[0]
    assert "date=1" in seen[0]


def test_plain_dry_run_makes_zero_http_requests(run_cli):
    """dry-run without --fetch-events must not open a socket or call /v4/sports."""

    def boom(request):
        raise AssertionError(request.url.path)

    code, out, err = run_cli(
        "--season",
        "2024-25",
        "--dry-run",
        transport=httpx.MockTransport(boom),
        environ={},
    )
    assert code == 0
    assert err == ""
    assert "total estimated credits: 520,000" in out
    assert "400 credits per game" in out


def test_dry_run_fetch_respects_a_zero_credit_cap(run_cli, fake):
    """--max-credits 0 stops the events endpoint before the first paid call."""
    code, _out, err = run_cli(
        "--season",
        "2024-25",
        "--start-date",
        "2024-11-12",
        "--end-date",
        "2024-11-13",
        "--dry-run",
        "--fetch-events",
        "--max-credits",
        "0",
    )
    assert code == 3
    assert "max-credits" in err
    assert fake.event_calls == []
    assert fake.odds_calls == []
    assert fake.quota_calls == []


def test_anchored_spend_tracks_the_account_delta():
    """With a baseline and increasing counters, spent is the account delta."""
    guard = CreditGuard(max_credits=250)
    guard.anchor(
        {"x-requests-used": "5000", "x-requests-last": "0", "x-requests-remaining": "1000"}
    )
    guard.check(100)
    guard.record({"x-requests-used": "5100", "x-requests-last": "100"}, 100)
    guard.record({"x-requests-used": "5300", "x-requests-last": "100"}, 100)
    assert guard.spent == 300
    with pytest.raises(CreditGuardStop, match="max-credits"):
        guard.check(100)


def test_account_cap_holds_when_the_counter_is_present():
    """A known x-requests-used at the account cap blocks the next estimate."""
    guard = CreditGuard(max_credits=None, max_account_used=100)
    guard.anchor({"x-requests-used": "100", "x-requests-last": "0"})
    with pytest.raises(CreditGuardStop, match="max-account-used"):
        guard.check(1)


def test_max_credits_zero_and_negative_block_paid_calls(run_cli, fake, window):
    """0 and negative caps still allow the free sports anchor, then stop."""
    code, _out, err = run_cli(*window, "--max-credits", "0")
    assert code == 3
    assert "max-credits" in err
    assert fake.odds_calls == []
    assert fake.event_calls == []
    assert fake.quota_calls == ["/v4/sports"]

    code, _out, err = run_cli(*window, "--max-credits", "-5")
    assert code == 3
    assert fake.odds_calls == []
    assert fake.event_calls == []


def test_resume_does_not_repeat_paid_calls(run_cli, fake, window):
    """A second run re-reads the free counter and does not repurchase snapshots."""
    run_cli(*window, "--max-credits", "100000", "--limit-games", "1")
    paid = (len(fake.odds_calls), len(fake.event_calls))
    quota = len(fake.quota_calls)
    code, out, _err = run_cli(*window, "--max-credits", "100000", "--limit-games", "1")
    assert code == 0
    assert (len(fake.odds_calls), len(fake.event_calls)) == paid
    assert len(fake.quota_calls) == quota + 1
    assert "skipped" in out


def test_atomic_replace_keeps_the_previous_snapshot(tmp_path, monkeypatch):
    """A write failure leaves the previous valid file and no temp file behind."""
    target = tmp_path / "snap.json"
    storage.write_json_atomic(target, _valid_snapshot())

    def boom(*_args, **_kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(storage.os, "fsync", boom)
    with pytest.raises(OSError, match="disk full"):
        storage.write_json_atomic(target, {"schema_version": 1, "event_id": "new"})
    assert json.loads(target.read_text(encoding="utf-8"))["event_id"] == "evt"
    assert storage.read_valid_snapshot(target, "evt") is not None
    assert list(tmp_path.glob("*.tmp")) == []
    assert list(tmp_path.glob("*.gz")) == []


def test_leftover_temp_file_is_not_a_valid_snapshot(tmp_path):
    """A crash temp is not the snapshot a resumed run would skip."""
    path = storage.snapshot_path(tmp_path, "basketball_nba", "2024-25", "evt", "T-1h")
    storage.write_json_atomic(path, _valid_snapshot())
    leftover = path.parent / ".T-1h.json.crash.tmp"
    leftover.write_text("{", encoding="utf-8")
    assert storage.read_valid_snapshot(path, "evt") is not None
    assert storage.read_valid_snapshot(leftover, "evt") is None


def test_truncated_snapshot_is_not_skipped(tmp_path):
    """A partial JSON target is invalid, so a resume must fetch it again."""
    path = storage.snapshot_path(tmp_path, "basketball_nba", "2024-25", "evt", "T-1h")
    path.parent.mkdir(parents=True)
    path.write_text('{"schema_version": 1, "event_id": "evt"', encoding="utf-8")
    assert storage.read_valid_snapshot(path, "evt") is None


def test_api_key_is_absent_from_cli_output_and_snapshots(run_cli, fake, tmp_path, window):
    """The key stays out of stdout, stderr, request params, and written JSON."""
    code, out, err = run_cli(*window, "--max-credits", "100000", "--limit-games", "1")
    assert code == 0
    blob = out + err
    for path in tmp_path.rglob("*.json"):
        blob += path.read_text(encoding="utf-8")
    assert KEY not in blob
    assert "apiKey=" not in blob
    for path, params in fake.calls:
        assert "apiKey" not in params
        assert KEY not in path
    for path in fake.quota_calls:
        assert KEY not in path


def test_status_error_text_cannot_echo_the_key_or_raise_for_status():
    """Auth failures are AuthError, and a body that echoes the key is masked."""

    def handler(request):
        message = f"GET {request.url} apiKey={PROBE_KEY} token {PROBE_KEY}"
        return httpx.Response(401, json={"message": message})

    client = _client(handler, max_retries=4)
    with pytest.raises(AuthError) as exc_info:
        client.get("/v4/historical/sports/basketball_nba/events", {"date": "1"})
    text = str(exc_info.value)
    assert PROBE_KEY not in text
    assert "apiKey=***" in text
    assert not isinstance(exc_info.value, httpx.HTTPStatusError)
    assert "for url" not in text


def test_normal_requests_put_the_key_in_the_header_only():
    """The downloader's own client sends x-api-key and not an apiKey query."""
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"data": []}, headers={"x-requests-last": "0"})

    client = _client(handler, max_retries=0)
    client.get("/v4/sports", {})
    assert seen[0].headers["x-api-key"] == PROBE_KEY
    assert PROBE_KEY not in str(seen[0].url)
    assert "apiKey" not in str(seen[0].url)


def test_snapshot_header_allowlist_excludes_credentials():
    """Persisted response headers are the three quota counters only."""
    assert set(HEADER_KEYS) == {
        "x-requests-used",
        "x-requests-remaining",
        "x-requests-last",
    }


def test_unknown_season_and_path_seasons_make_no_requests(run_cli, fake):
    """Season text is checked against the table before any HTTP call."""
    for season in ("..", "2024-25/../../tmp", "basketball_wnba"):
        code, _out, err = run_cli("--season", season, "--max-credits", "10")
        assert code == 2
        assert season.split("/")[0] in err or "unknown season" in err
    assert fake.calls == []
    assert fake.quota_calls == []


def test_published_season_bounds_do_not_overlap():
    """2025-26 ends in June 2026 and 2026-27 starts the following October."""
    assert config.SEASONS["2025-26"] == (date(2025, 10, 21), date(2026, 6, 30))
    assert config.SEASONS["2026-27"] == (date(2026, 10, 1), date(2027, 6, 30))
    assert config.SEASONS["2023-24"] == (date(2023, 10, 24), date(2024, 6, 17))
    assert config.SEASONS["2024-25"] == (date(2024, 10, 22), date(2025, 6, 22))
    windows = sorted(config.SEASONS.values())
    for (_start, earlier_end), (later_start, _end) in zip(windows, windows[1:], strict=False):
        assert earlier_end < later_start
    assert config.SPORT == "basketball_nba"
    assert "sport" not in download_events.__code__.co_varnames


def test_eastern_evening_tips_follow_the_noon_utc_grid():
    """A June 30 8:30pm ET tip is kept; a July 1 8:30pm ET tip is in no season."""
    june_30_evening = datetime(2026, 7, 1, 0, 30, tzinfo=UTC)
    july_1_evening = datetime(2026, 7, 2, 0, 30, tzinfo=UTC)
    assert _window_covers("2025-26", june_30_evening)
    assert not _window_covers("2026-27", june_30_evening)
    assert not _window_covers("2025-26", july_1_evening)
    assert not _window_covers("2026-27", july_1_evening)
    opening = datetime(2025, 10, 21, 23, 30, tzinfo=UTC)
    assert _window_covers("2025-26", opening)
    before_noon = datetime(2025, 10, 21, 11, 0, tzinfo=UTC)
    assert not _window_covers("2025-26", before_noon)
    first = window_starts(date(2025, 10, 21), date(2025, 10, 21), 1)[0]
    assert first == datetime(2025, 10, 21, 12, 0, tzinfo=UTC)
    assert window_end(first, 1) == datetime(2025, 10, 22, 11, 59, 59, tzinfo=UTC)


def test_leap_day_play_in_and_finals_dates_are_inside_their_seasons():
    """Feb 29 2024, the 2026 play-in, and June finals sit inside the closed windows."""
    days_2023_24 = [query.date() for query in window_starts(*config.SEASONS["2023-24"], 1)]
    assert date(2024, 2, 29) in days_2023_24
    start, end = config.SEASONS["2025-26"]
    assert start <= date(2026, 4, 15) <= end
    assert start <= date(2026, 6, 15) <= end
    play_in_tip = datetime(2026, 4, 16, 0, 0, tzinfo=UTC)
    assert _window_covers("2025-26", play_in_tip)
    assert not _window_covers("2026-27", play_in_tip)


def test_wnba_rows_are_not_kept_as_nba_events():
    """The events filter compares sport_key to the NBA constant."""
    body = {
        "data": [
            {
                "id": "wnba1",
                "sport_key": "basketball_wnba",
                "commence_time": "2024-11-13T00:00:00Z",
            }
        ]
    }
    assert _events_from(body, LO, HI) == []


def test_snapshot_offsets_cross_utc_midnight(tmp_path):
    """T-12h and T-1h of a 00:30Z tip are timestamps on the previous UTC date."""
    seen: list[dict[str, str]] = []

    def handler(request):
        seen.append(dict(request.url.params))
        return httpx.Response(404, json={"message": "missing"})

    client = _client(handler, max_retries=0)
    guard = CreditGuard(max_credits=10_000)
    guard.anchor({"x-requests-used": "0", "x-requests-last": "0", "x-requests-remaining": "100"})
    tip = datetime(2024, 11, 13, 0, 30, tzinfo=UTC)
    download_events(
        client,
        guard,
        tmp_path,
        "2024-25",
        [Event("evt0001", tip)],
        lambda: NOW,
        points=lambda ev: offset_points(ev, (12, 1)),
    )
    assert [item["date"] for item in seen] == [
        "2024-11-12T12:30:00Z",
        "2024-11-12T23:30:00Z",
    ]
    assert all("apiKey" not in item for item in seen)
    fall_back = datetime(2024, 11, 3, 6, 30, tzinfo=UTC) - timedelta(hours=1)
    assert fall_back == datetime(2024, 11, 3, 5, 30, tzinfo=UTC)


def test_retry_after_is_capped_and_non_numeric_values_do_not_crash():
    """Retry-After is at most 60s, and an HTTP-date falls back to exponential backoff."""
    sleeps: list[float] = []
    codes = iter([429, 200])

    def handler(_request):
        code = next(codes)
        if code == 429:
            return httpx.Response(429, headers={"Retry-After": "10000"})
        return httpx.Response(200, json={"data": []})

    client = OddsClient(
        PROBE_KEY,
        transport=httpx.MockTransport(handler),
        min_interval=0,
        sleep=sleeps.append,
        max_retries=1,
    )
    assert client.get("/v4/x", {}).status == 200
    assert sleeps == [60.0]

    sleeps.clear()
    codes = iter([429, 200])

    def dated(_request):
        code = next(codes)
        if code == 429:
            return httpx.Response(429, headers={"Retry-After": "Wed, 21 Oct 2015 07:28:00 GMT"})
        return httpx.Response(200, json={"data": []})

    client = OddsClient(
        PROBE_KEY,
        transport=httpx.MockTransport(dated),
        min_interval=0,
        sleep=sleeps.append,
        max_retries=1,
    )
    assert client.get("/v4/x", {}).status == 200
    assert len(sleeps) == 1
    assert 0 <= sleeps[0] <= 60


def test_remaining_header_still_enforces_the_floor_when_it_is_negative():
    """A negative x-requests-remaining stops the next call via --min-remaining."""
    guard = CreditGuard(max_credits=10_000, min_remaining=0)
    guard.record({"x-requests-last": "1", "x-requests-remaining": "-5"}, 1)
    with pytest.raises(CreditGuardStop, match="min-remaining"):
        guard.check(1)


def test_call_cost_upper_bound_is_ten_per_requested_market():
    """The pre-check estimate matches 10 credits times markets times regions."""
    assert call_cost(MARKETS, REGIONS) == 100
    assert config.CREDITS_PER_MARKET_PER_REGION == 10
    assert config.EVENTS_CALL_COST == 1
    assert config.OFFSET_HOURS == (12, 6, 3, 1)
