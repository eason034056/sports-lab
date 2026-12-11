from datetime import UTC, datetime

from odds_history import config


def test_ten_full_game_markets():
    assert len(config.MARKETS) == 10
    assert len(set(config.MARKETS)) == 10
    assert set(config.MARKETS) == {
        "player_points",
        "player_rebounds",
        "player_assists",
        "player_threes",
        "player_steals",
        "player_blocks",
        "player_points_rebounds_assists",
        "player_points_rebounds",
        "player_points_assists",
        "player_rebounds_assists",
    }


def test_snapshot_offsets_and_labels():
    assert config.OFFSET_HOURS == (12, 6, 3, 1)
    assert [config.point_label(h) for h in config.OFFSET_HOURS] == [
        "T-12h",
        "T-6h",
        "T-3h",
        "T-1h",
    ]


def test_call_cost_is_ten_per_market_per_region():
    assert config.call_cost(config.MARKETS, ("us",)) == 100
    assert config.call_cost(("player_points",), ("us", "uk")) == 20


def test_three_seasons_with_configurable_windows():
    assert list(config.SEASONS) == ["2023-24", "2024-25", "2025-26"]
    start, end = config.SEASONS["2024-25"]
    assert (start.isoformat(), end.isoformat()) == ("2024-10-22", "2025-06-22")
    assert config.SEASONS["2025-26"][1] is None  # open-ended: runs to today


def test_props_history_starts_2023_05_03():
    assert config.PROPS_START == datetime(2023, 5, 3, 5, 30, tzinfo=UTC)


def test_full_estimate_is_about_1_56_million():
    per_season = config.ASSUMED_GAMES_PER_SEASON * 4 * 100
    assert per_season * 3 == 1_560_000
