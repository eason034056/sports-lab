"""Names and row shape for point-in-time features.

``features`` on a row is the model input. The line, the book count, and the
odds timestamp sit beside that map so a caller can score a prop without
folding the price into the model.
"""

from __future__ import annotations

from array import array
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from types import MappingProxyType

from db.constants import MARKETS

# A combo market is the sum of these box-score columns. One null column makes
# the whole combo null for that game.
MARKET_COMPONENTS: Mapping[str, tuple[str, ...]] = MappingProxyType(
    {
        "pts": ("pts",),
        "reb": ("reb",),
        "ast": ("ast",),
        "fg3m": ("fg3m",),
        "stl": ("stl",),
        "blk": ("blk",),
        "pr": ("pts", "reb"),
        "pa": ("pts", "ast"),
        "ra": ("reb", "ast"),
        "pra": ("pts", "reb", "ast"),
    }
)

# Add 1 when the same database rows start to give different feature values.
# Models trained on the old values then stop loading until they are retrained.
#   1: a past game counts for the club the player is on today
#   2: a past game counts for the club the player was on in that game
#   3: an injury report from before 2025-12-22 counts only once it was public
FEATURE_VERSION = 3

FEATURE_NAMES: tuple[str, ...] = (
    "player_target_mean_5",
    "player_target_mean_10",
    "player_target_mean_season",
    "player_target_ewma_5",
    "player_target_ewma_10",
    "player_target_std_10",
    "player_min_mean_5",
    "player_min_mean_10",
    "player_min_ewma_5",
    "player_pts_mean_5",
    "player_reb_mean_5",
    "player_ast_mean_5",
    "player_fg3m_mean_5",
    "player_stl_mean_5",
    "player_blk_mean_5",
    "player_games_played",
    "player_starter_rate_5",
    "player_starter_rate_10",
    "is_home",
    "rest_days",
    "is_b2b",
    "team_pts_mean_5",
    "team_pts_ewma_5",
    "team_target_stat_mean_5",
    "team_games_played",
    "opp_pts_allowed_mean_5",
    "opp_pts_allowed_ewma_5",
    "opp_target_stat_allowed_mean_5",
    "opp_games_played",
    "injury_report_available",
    "player_injury_out",
    "player_injury_doubtful",
    "player_injury_questionable",
    "player_injury_probable",
    "team_teammates_out",
    "team_teammates_doubtful",
    "team_teammates_questionable",
    "team_missing_min_out",
    "opp_players_out",
)

_BANNED_TOKENS = ("line", "odds", "price", "vig", "book", "vendor", "edge", "implied")

if set(MARKET_COMPONENTS) != set(MARKETS):
    raise RuntimeError("MARKET_COMPONENTS must cover db.constants.MARKETS")


def assert_line_free(feature_names: Iterable[str]) -> None:
    """Raise when a feature name carries a price, a line, or a book.

    The check is a case-insensitive substring match on ``line``, ``odds``,
    ``price``, ``vig``, ``book``, ``vendor``, ``edge``, and ``implied``.
    """
    bad = [
        name for name in feature_names if any(token in name.casefold() for token in _BANNED_TOKENS)
    ]
    if bad:
        raise ValueError("feature names carry line or price information: " + ", ".join(bad))


assert_line_free(FEATURE_NAMES)

_FEATURE_INDEX = {name: index for index, name in enumerate(FEATURE_NAMES)}


class FeatureMap(Mapping[str, float]):
    """Read-only feature values stored in ``FEATURE_NAMES`` order.

    The values sit in one ``array('d')`` so a historical build can keep
    labeled rows without a 39-key dict on every row. Lookup, iteration, and
    ``dict(features)`` match the old mapping.
    """

    __slots__ = ("_values",)

    def __init__(self, values: Sequence[float]) -> None:
        if len(values) != len(FEATURE_NAMES):
            raise ValueError("features must contain FEATURE_NAMES in order")
        packed = array("d")
        for value in values:
            packed.append(float(value))
        self._values = packed

    @classmethod
    def from_mapping(cls, values: Mapping[str, float]) -> FeatureMap:
        """Return ``values`` as a ``FeatureMap``, reusing one that already is."""
        if isinstance(values, cls):
            return values
        return cls(tuple(values[name] for name in FEATURE_NAMES))

    def __getitem__(self, name: str) -> float:
        try:
            index = _FEATURE_INDEX[name]
        except KeyError:
            raise KeyError(name) from None
        return float(self._values[index])

    def __iter__(self):
        return iter(FEATURE_NAMES)

    def __len__(self) -> int:
        return len(FEATURE_NAMES)


@dataclass(frozen=True, slots=True)
class FeatureRow:
    """One player, market, and snapshot that can be scored at ``as_of``.

    ``line`` and ``book_count`` describe the selected ``odds_median`` row.
    ``features`` does not include them. ``tip_utc`` is the game's tip, which
    is the cutoff for prior games. ``as_of`` is that cutoff's UTC instant.
    """

    game_id: int
    player_id: int
    team_id: int | None
    opponent_team_id: int | None
    market: str
    snapshot_point: str
    tip_utc: datetime
    as_of: datetime
    line: Decimal
    book_count: int
    odds_available_at: datetime
    features: Mapping[str, float]

    def __post_init__(self) -> None:
        if tuple(self.features) != FEATURE_NAMES:
            raise ValueError("features must contain FEATURE_NAMES in order")


@dataclass(frozen=True, slots=True)
class RosterFeatureRow:
    """One player and market scored without requiring an odds quote.

    The default player universe is every ``players.team_id`` equal to the
    target game's home or away team. That is the current team id, not a
    historical roster. ``features`` uses the same history rules as
    ``FeatureRow`` and does not include a line.
    """

    game_id: int
    player_id: int
    team_id: int | None
    opponent_team_id: int | None
    market: str
    snapshot_point: str
    tip_utc: datetime
    as_of: datetime
    features: Mapping[str, float]

    def __post_init__(self) -> None:
        if tuple(self.features) != FEATURE_NAMES:
            raise ValueError("features must contain FEATURE_NAMES in order")
