"""End-to-end through the CLI against the synthetic API."""

import json
from datetime import date, timedelta

from conftest import KEY, NOW, iso, parse
from odds_history import config
from odds_history.config import MARKETS


def files(tmp_path):
    return sorted(p for p in (tmp_path / "basketball_nba").rglob("T-*.json"))


def test_downloads_four_snapshots_per_game_at_tip_minus_offsets(run_cli, fake, tmp_path, window):
    code, out, err = run_cli(*window, "--max-credits", "100000")
    assert code == 0, err
    assert len(files(tmp_path)) == 8  # 2 games x 4 points
    for eid, tip in fake.games:
        for h in (12, 6, 3, 1):
            path = tmp_path / "basketball_nba" / "2024-25" / eid / f"T-{h}h.json"
            env = json.loads(path.read_text())
            assert env["requested_date"] == iso(tip - timedelta(hours=h))
    asked = [c[1]["date"] for c in fake.odds_calls]
    assert iso(fake.games[0][1] - timedelta(hours=12)) in asked


def test_odds_request_shape(run_cli, fake, window):
    run_cli(*window, "--max-credits", "100000", "--limit-games", "1")
    path, params = fake.odds_calls[0]
    assert path == "/v4/historical/sports/basketball_nba/events/evt0001/odds"
    assert params["regions"] == "us"
    assert params["oddsFormat"] == "american"
    assert params["dateFormat"] == "iso"
    assert params["markets"].split(",") == list(MARKETS)
    assert "apiKey" not in params


def test_visible_time_is_the_returned_timestamp_not_the_requested_one(
    run_cli, fake, tmp_path, window
):
    run_cli(*window, "--max-credits", "100000", "--limit-games", "1")
    env = json.loads((tmp_path / "basketball_nba/2024-25/evt0001/T-1h.json").read_text())
    assert env["visible_time"] == env["body"]["timestamp"]
    assert env["visible_time"] != env["requested_date"]
    assert parse(env["visible_time"]) < parse(env["requested_date"])


def test_envelope_records_headers_markets_and_never_the_key(run_cli, tmp_path, window):
    run_cli(*window, "--max-credits", "100000", "--limit-games", "1")
    raw = (tmp_path / "basketball_nba/2024-25/evt0001/T-6h.json").read_text()
    env = json.loads(raw)
    assert set(env["headers"]) == {"x-requests-used", "x-requests-remaining", "x-requests-last"}
    assert env["headers"]["x-requests-last"] == "100"
    assert env["markets_requested"] == list(MARKETS)
    assert env["markets_returned"] == sorted(MARKETS)
    assert env["bookmaker_count"] == 2
    assert env["requested_at"] == iso(NOW)
    assert env["body"]["data"]["id"] == "evt0001"
    assert KEY not in raw
    assert "apiKey" not in raw


def test_second_run_skips_everything_already_saved(run_cli, fake, window):
    run_cli(*window, "--max-credits", "100000")
    first = len(fake.calls)
    code, out, _ = run_cli(*window, "--max-credits", "100000")
    assert code == 0
    assert len(fake.calls) == first  # no odds calls, and the event list came from the cache
    assert "skipped 8" in out


def test_corrupt_file_is_redownloaded(run_cli, fake, tmp_path, window):
    run_cli(*window, "--max-credits", "100000", "--limit-games", "1")
    bad = tmp_path / "basketball_nba/2024-25/evt0001/T-3h.json"
    bad.write_text("{trunc")
    before = len(fake.odds_calls)
    run_cli(*window, "--max-credits", "100000", "--limit-games", "1")
    assert len(fake.odds_calls) == before + 1
    assert json.loads(bad.read_text())["event_id"] == "evt0001"


def test_limit_games_and_event_id_filters(run_cli, fake, tmp_path, window):
    run_cli(*window, "--max-credits", "100000", "--event-id", "evt0002")
    assert {p.parent.name for p in files(tmp_path)} == {"evt0002"}
    run_cli(*window, "--max-credits", "100000", "--limit-games", "1")
    assert {p.parent.name for p in files(tmp_path)} == {"evt0001", "evt0002"}


def test_credit_guard_stops_before_overspending_and_exits_nonzero(run_cli, fake, tmp_path, window):
    code, out, err = run_cli(*window, "--max-credits", "250")
    assert code == 3
    assert "max-credits" in err
    assert fake.used <= 250
    assert len(fake.odds_calls) == 2  # 2 x 100 + the cheap events calls; a third would pass 250


def test_guard_stop_is_resumable(run_cli, fake, tmp_path, window):
    run_cli(*window, "--max-credits", "250")
    code, _, _ = run_cli(*window, "--max-credits", "100000")
    assert code == 0
    assert len(files(tmp_path)) == 8
    assert len(fake.odds_calls) == 8  # nothing fetched twice


def test_min_remaining_floor_stops_the_run(run_cli, fake, window):
    fake.remaining = 350
    code, _, err = run_cli(*window, "--max-credits", "100000", "--min-remaining", "200")
    assert code == 3
    assert "min-remaining" in err
    assert fake.remaining >= 200


def test_cost_is_by_returned_markets_and_missing_markets_are_recorded(
    run_cli, fake, tmp_path, window
):
    fake.market_filter = lambda eid, requested, tip, markets: (
        [m for m in markets if m in ("player_points", "player_assists")]
        if tip - requested >= timedelta(hours=12)
        else markets
    )
    run_cli(*window, "--max-credits", "100000", "--limit-games", "1")
    far = json.loads((tmp_path / "basketball_nba/2024-25/evt0001/T-12h.json").read_text())
    assert far["markets_returned"] == ["player_assists", "player_points"]
    assert far["headers"]["x-requests-last"] == "20"


def test_empty_snapshot_is_saved_so_it_is_not_asked_again(run_cli, fake, tmp_path, window):
    fake.market_filter = lambda *a: []
    run_cli(*window, "--max-credits", "100000", "--limit-games", "1")
    env = json.loads((tmp_path / "basketball_nba/2024-25/evt0001/T-1h.json").read_text())
    assert env["markets_returned"] == []
    assert env["bookmaker_count"] == 0
    before = len(fake.odds_calls)
    run_cli(*window, "--max-credits", "100000", "--limit-games", "1")
    assert len(fake.odds_calls) == before


def test_snapshots_before_props_history_or_in_the_future_are_skipped(
    run_cli, fake, tmp_path, monkeypatch
):
    # a season that opens before props history exists, to exercise the clamp
    monkeypatch.setitem(config.SEASONS, "2023-24", (date(2023, 5, 1), date(2024, 6, 17)))
    fake.games = [
        ("old00001", parse("2023-05-03T12:30:00Z")),  # T-12h is before 2023-05-03T05:30Z
        ("future01", NOW + timedelta(hours=4)),  # T-3h and T-1h are still in the future
    ]
    code, out, _ = run_cli(
        "--season",
        "2023-24",
        "--start-date",
        "2023-05-03",
        "--end-date",
        "2023-05-03",
        "--max-credits",
        "100000",
    )
    assert code == 0
    got = {(p.parent.name, p.stem) for p in files(tmp_path)}
    assert ("old00001", "T-12h") not in got
    assert ("old00001", "T-6h") in got
    code, _, _ = run_cli(
        "--season",
        "2026-27",
        "--start-date",
        NOW.date().isoformat(),
        "--end-date",
        NOW.date().isoformat(),
        "--max-credits",
        "100000",
    )
    got = {(p.parent.name, p.stem) for p in files(tmp_path)}
    assert ("future01", "T-12h") in got
    assert ("future01", "T-3h") not in got
    assert ("future01", "T-1h") not in got


def test_event_list_is_cached_on_disk(run_cli, fake, window):
    run_cli(*window, "--max-credits", "100000", "--limit-games", "1")
    n_events = len(fake.event_calls)
    assert n_events >= 1
    run_cli(*window, "--max-credits", "100000", "--limit-games", "1")
    assert len(fake.event_calls) == n_events


def test_server_errors_exhaust_retries_and_exit_nonzero(run_cli, fake, window):
    fake.fail_next = [500] * 20
    code, _, err = run_cli(*window, "--max-credits", "100000", "--max-retries", "2")
    assert code == 4
    assert "retries" in err


def test_a_429_is_retried_transparently(run_cli, fake, tmp_path, window):
    fake.fail_next = [429]
    code, _, _ = run_cli(*window, "--max-credits", "100000", "--limit-games", "1")
    assert code == 0
    assert len(files(tmp_path)) == 4


def test_key_never_appears_in_output(run_cli, fake, window):
    fake.fail_next = [500] * 20
    _, out, err = run_cli(*window, "--max-credits", "100000", "--max-retries", "1")
    assert KEY not in out + err


def test_credits_used_matches_the_account_counter_when_failed_attempts_are_billed(
    run_cli, fake, window
):
    fake.bill_failures = 100
    fake.fail_next = [500, 503]  # billed, no quota headers, then retried
    code, out, err = run_cli(*window, "--max-credits", "100000", "--limit-games", "1")
    assert code == 0, err
    assert fake.used > 400
    assert f"credits used this run: {fake.used:,}" in out


def test_billed_retries_cannot_push_the_account_past_the_cap(run_cli, fake, window):
    fake.bill_failures = 100
    fake.fail_next = [500]
    code, _, err = run_cli(*window, "--max-credits", "250")
    assert code == 3
    assert "max-credits" in err
    assert fake.used <= 250


def test_account_cap_counts_spend_from_before_this_run(run_cli, fake, window):
    fake.used = 10_000
    fake.remaining = 990_000
    code, _, err = run_cli(*window, "--max-credits", "250", "--max-account-used", "10250")
    assert code == 3
    assert fake.used <= 10_250


def test_max_account_used_stops_with_its_own_message(run_cli, fake, window):
    fake.used = 1000
    code, _, err = run_cli(*window, "--max-credits", "100000", "--max-account-used", "1050")
    assert code == 3
    assert "max-account-used" in err
    assert fake.used <= 1050


def test_the_account_counter_is_read_once_for_free_before_any_paid_call(run_cli, fake, window):
    run_cli(*window, "--max-credits", "100000", "--limit-games", "1")
    assert len(fake.quota_calls) == 1


def test_summary_shows_the_account_counter(run_cli, fake, window):
    fake.used = 500
    _, out, _ = run_cli(*window, "--max-credits", "100000", "--limit-games", "1")
    assert f"account used: {fake.used:,}" in out


def test_failed_calls_name_the_event_and_never_the_key(run_cli, fake, window):
    fake.missing_events = {"evt0001"}
    code, out, err = run_cli(*window, "--max-credits", "100000")
    assert code == 1
    assert "evt0001" in out + err
    assert "T-12h" in out
    assert KEY not in out + err
