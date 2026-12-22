"""2025-26 and 2026-27 are separate seasons: no game can land in the wrong one."""

import json
from datetime import UTC, datetime

import pytest

JUNE = ("jun00001", datetime(2026, 6, 10, 0, 40, tzinfo=UTC))  # 2025-26 finals
OCT = ("oct00001", datetime(2026, 10, 30, 23, 0, tzinfo=UTC))  # 2026-27 regular season
LATE_JUNE_ET = ("jun00002", datetime(2026, 7, 1, 0, 30, tzinfo=UTC))  # 8:30 pm ET on June 30


@pytest.fixture
def games():
    return [JUNE, LATE_JUNE_ET, OCT]


def season_dirs(tmp_path, season):
    root = tmp_path / "basketball_nba" / season
    if not root.exists():
        return set()
    return {p.name for p in root.iterdir() if p.is_dir() and p.name != "_events"}


def test_2025_26_keeps_june_games_and_drops_october_ones(run_cli, tmp_path):
    code, out, err = run_cli("--season", "2025-26", "--max-credits", "100000")
    assert code == 0, err
    assert season_dirs(tmp_path, "2025-26") == {"jun00001", "jun00002"}
    assert "2025-26: 2 games found" in out


def test_2026_27_gets_the_october_games_only(run_cli, tmp_path):
    code, out, err = run_cli("--season", "2026-27", "--max-credits", "100000")
    assert code == 0, err
    assert season_dirs(tmp_path, "2026-27") == {"oct00001"}
    env = json.loads((tmp_path / "basketball_nba/2026-27/oct00001/T-12h.json").read_text())
    assert env["season"] == "2026-27"
    assert season_dirs(tmp_path, "2025-26") == set()


def test_both_seasons_in_one_run_do_not_share_games(run_cli, tmp_path):
    code, _, err = run_cli("--season", "2025-26", "--season", "2026-27", "--max-credits", "100000")
    assert code == 0, err
    assert season_dirs(tmp_path, "2025-26") == {"jun00001", "jun00002"}
    assert season_dirs(tmp_path, "2026-27") == {"oct00001"}


def test_end_date_cannot_stretch_a_season_past_its_window(run_cli, tmp_path):
    code, _, err = run_cli(
        "--season",
        "2025-26",
        "--start-date",
        "2026-06-01",
        "--end-date",
        "2026-11-30",
        "--max-credits",
        "100000",
    )
    assert code == 0, err
    assert "oct00001" not in season_dirs(tmp_path, "2025-26")


def test_start_date_cannot_reach_back_into_the_previous_season(run_cli, tmp_path):
    code, _, err = run_cli(
        "--season",
        "2026-27",
        "--start-date",
        "2026-06-01",
        "--max-credits",
        "100000",
    )
    assert code == 0, err
    assert season_dirs(tmp_path, "2026-27") == {"oct00001"}


def test_an_events_list_that_leaks_other_seasons_games_is_filtered(run_cli, fake, tmp_path):
    fake.ignore_event_filter = True  # every events window returns all three games
    code, out, err = run_cli("--season", "2025-26", "--max-credits", "100000")
    assert code == 0, err
    assert season_dirs(tmp_path, "2025-26") == {"jun00001", "jun00002"}
    assert "2025-26: 2 games found" in out


def test_cached_events_from_another_season_are_not_reused(run_cli, fake, tmp_path):
    fake.ignore_event_filter = True
    run_cli("--season", "2025-26", "--max-credits", "100000")
    # an old run saved the October windows under 2025-26/_events: dry-run must not count them
    code, out, _ = run_cli("--season", "2025-26", "--dry-run")
    assert code == 0
    assert "2 games" in out


def test_season_override_cannot_move_the_boundary_game(run_cli, fake, tmp_path):
    fake.ignore_event_filter = True
    run_cli("--season", "2026-27", "--max-credits", "100000")
    assert season_dirs(tmp_path, "2026-27") == {"oct00001"}
