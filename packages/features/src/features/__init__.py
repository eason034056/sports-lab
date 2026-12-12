"""Point-in-time features for full-game player props."""

from features.builder import build_features
from features.contract import (
    FEATURE_NAMES,
    MARKET_COMPONENTS,
    FeatureRow,
    assert_line_free,
)

__all__ = [
    "FEATURE_NAMES",
    "MARKET_COMPONENTS",
    "FeatureRow",
    "assert_line_free",
    "build_features",
]

__version__ = "0.1.0"
