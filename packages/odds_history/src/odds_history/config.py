"""Static settings: sport, markets, snapshot offsets, season windows, costs."""

from __future__ import annotations

from datetime import UTC, date, datetime

SPORT = "basketball_nba"
REGIONS: tuple[str, ...] = ("us",)
ODDS_FORMAT = "american"
DATE_FORMAT = "iso"

MARKETS: tuple[str, ...] = (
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
)

# Hours before tip (the event's commence_time) at which snapshots are taken.
OFFSET_HOURS: tuple[int, ...] = (12, 6, 3, 1)

# The news grid. An old injury report was public 30 to 31 minutes after the full hour, so the
# first price is from before the report and the second from after it.
NEWS_REPORTS = 6
NEWS_MINUTES: tuple[int, int] = (25, 40)
# Six pairs, and one more price when tip is between the two minutes.
NEWS_POINTS_MAX = 2 * NEWS_REPORTS + 1

# Player props only exist in the historical API after this moment.
PROPS_START = datetime(2023, 5, 3, 5, 30, tzinfo=UTC)

# (first day, last day) per season, regular season plus playoffs. Windows are closed and
# never overlap, so a game belongs to exactly one season.
SEASONS: dict[str, tuple[date, date]] = {
    "2023-24": (date(2023, 10, 24), date(2024, 6, 17)),
    "2024-25": (date(2024, 10, 22), date(2025, 6, 22)),
    "2025-26": (date(2025, 10, 21), date(2026, 6, 30)),
    "2026-27": (date(2026, 10, 1), date(2027, 6, 30)),
}


def season_window(
    season: str, start: date | None = None, end: date | None = None
) -> tuple[date, date]:
    """The season's days, narrowed (never widened) by optional start/end overrides."""
    first, last = SEASONS[season]
    return max(start or first, first), min(end or last, last)


ASSUMED_GAMES_PER_SEASON = 1300
CREDITS_PER_MARKET_PER_REGION = 10
EVENTS_CALL_COST = 1


def call_cost(markets: tuple[str, ...] | list[str], regions: tuple[str, ...] | list[str]) -> int:
    """Upper bound for one event-odds call: 10 credits per market per region."""
    return CREDITS_PER_MARKET_PER_REGION * len(markets) * len(regions)


def point_label(hours: int) -> str:
    return f"T-{hours}h"
