import httpx
from conftest import KEY
from odds_history.cli import main


def no_network(request):
    raise AssertionError(f"unexpected network call: {request.url.path}")


def test_dry_run_makes_zero_calls_and_estimates_from_cache(tmp_path, fake, window, env, capsys):
    from conftest import NOW

    base = ["download", "--out", str(tmp_path), "--rate-per-sec", "1000"]
    assert (
        main(
            [*base, *window, "--max-credits", "100000"],
            env=env,
            transport=fake.transport,
            sleep=lambda s: None,
            now=NOW,
        )
        == 0
    )
    capsys.readouterr()
    calls = len(fake.calls)
    code = main(
        [*base, *window, "--dry-run"],
        env={},
        transport=httpx.MockTransport(no_network),
        sleep=lambda s: None,
        now=NOW,
    )
    out = capsys.readouterr().out
    assert code == 0
    assert len(fake.calls) == calls
    assert "2 games" in out
    assert "400 credits per game" in out
    assert "0 snapshots left to fetch" in out  # everything is already saved


def test_dry_run_counts_only_pending_snapshots(tmp_path, fake, window, env, capsys):
    from conftest import NOW

    base = ["download", "--out", str(tmp_path), "--rate-per-sec", "1000"]
    main(
        [*base, *window, "--max-credits", "100000", "--limit-games", "1"],
        env=env,
        transport=fake.transport,
        sleep=lambda s: None,
        now=NOW,
    )
    capsys.readouterr()
    main(
        [*base, *window, "--dry-run"],
        env={},
        transport=httpx.MockTransport(no_network),
        sleep=lambda s: None,
        now=NOW,
    )
    out = capsys.readouterr().out
    assert "4 snapshots left to fetch" in out
    assert "total estimated credits: 400" in out


def test_dry_run_without_cache_uses_assumed_game_count(tmp_path, capsys):
    from conftest import NOW

    code = main(
        [
            "download",
            "--out",
            str(tmp_path),
            "--season",
            "2023-24",
            "--season",
            "2024-25",
            "--season",
            "2025-26",
            "--dry-run",
        ],
        env={},
        transport=httpx.MockTransport(no_network),
        sleep=lambda s: None,
        now=NOW,
    )
    out = capsys.readouterr().out
    assert code == 0
    assert "total estimated credits: 1,560,000" in out
    assert "assumed 1300 games" in out


def test_dry_run_fetch_events_flag_is_the_only_way_to_spend_credits(
    tmp_path, fake, window, env, capsys
):
    from conftest import NOW

    code = main(
        [
            "download",
            "--out",
            str(tmp_path),
            *window,
            "--dry-run",
            "--fetch-events",
            "--max-credits",
            "100000",
            "--rate-per-sec",
            "1000",
        ],
        env=env,
        transport=fake.transport,
        sleep=lambda s: None,
        now=NOW,
    )
    out = capsys.readouterr().out
    assert code == 0
    assert fake.odds_calls == []
    assert fake.event_calls  # cheap events endpoint only
    assert "2 games" in out
    assert "events endpoint" in out


def test_missing_key_exits_2_without_calls(run_cli, fake, window):
    code, _, err = run_cli(*window, "--max-credits", "1000", environ={})
    assert code == 2
    assert "ODDS_API_KEY" in err
    assert fake.calls == []


def test_max_credits_is_required_for_real_runs(run_cli, fake, window):
    code, _, err = run_cli(*window)
    assert code == 2
    assert "--max-credits" in err
    assert fake.calls == []


def test_unknown_season_is_rejected(run_cli, fake):
    code, _, err = run_cli("--season", "1999-00", "--max-credits", "10")
    assert code == 2
    assert fake.calls == []


def test_summary_reports_credits_without_secrets(run_cli, window):
    code, out, err = run_cli(*window, "--max-credits", "100000")
    assert code == 0
    assert "credits used" in out
    assert KEY not in out + err
