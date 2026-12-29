"""Point-in-time features for full-game player props."""

from features.builder import (
    active_roster_player_ids,
    build_features,
    build_roster_features,
    build_roster_features_for_cutoffs,
    iter_roster_features_for_cutoffs,
)
from features.contract import (
    FEATURE_NAMES,
    FEATURE_VERSION,
    MARKET_COMPONENTS,
    FeatureMap,
    FeatureRow,
    RosterFeatureRow,
    assert_line_free,
)

__all__ = [
    "FEATURE_NAMES",
    "FEATURE_VERSION",
    "MARKET_COMPONENTS",
    "active_roster_player_ids",
    "FeatureMap",
    "FeatureRow",
    "RosterFeatureRow",
    "assert_line_free",
    "build_features",
    "build_roster_features",
    "build_roster_features_for_cutoffs",
    "iter_roster_features_for_cutoffs",
]

__version__ = "0.1.0"
