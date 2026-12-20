"""Families, the 16-variant grid, and the labeled-row contract.

A variant is one cell of the 2 x 2 x 2 x 2 grid: pooled or per snapshot,
squared error or absolute error, direct combo targets or summed component
predictions, and box-score features alone or with game context. The prop
line is stored on the labeled row and is not a feature.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from types import MappingProxyType

from db.constants import MARKETS
from features.contract import FEATURE_NAMES, FeatureMap

MODEL_FAMILIES: tuple[str, ...] = ("lightgbm", "xgboost", "catboost")
MODEL_STATUSES: tuple[str, ...] = ("candidate", "live", "retired")
EXPERIMENT_SPLITS: tuple[str, ...] = ("walk_forward_val", "holdout_test")
BREAK_EVEN_HIT_RATE = 0.524

_TIME_POINT_MODES = ("pooled", "per_snapshot")
_OBJECTIVES = ("mean", "median")
_COMBO_MODES = ("direct", "sum_components")


class HoldoutAlreadyEvaluatedError(RuntimeError):
    """The holdout split for this experiment and market is already stored."""

    def __init__(self, experiment_id: str, market: str) -> None:
        self.experiment_id = experiment_id
        self.market = market
        super().__init__(
            f"holdout already evaluated for experiment {experiment_id} market {market}"
        )


def require_market(market: str) -> str:
    """Return ``market`` when it is one of the ten full-game markets."""
    if market not in MARKETS:
        raise ValueError(f"market must be one of {', '.join(MARKETS)}, not {market}")
    return market


def require_family(family: str) -> str:
    """Return ``family`` when it is an approved model library."""
    if family not in MODEL_FAMILIES:
        raise ValueError(f"family must be one of {', '.join(MODEL_FAMILIES)}, not {family}")
    return family


@dataclass(frozen=True, slots=True)
class VariantSpec:
    """One cell of the modeling grid.

    ``time_point_mode`` is ``pooled`` (one model, plus numeric hours before
    tip) or ``per_snapshot`` (one model per ``12h``, ``6h``, ``3h``, and
    ``1h``). ``objective`` is ``mean`` (squared error) or ``median``
    (absolute error). ``combo_mode`` is ``direct`` or ``sum_components``.
    ``include_game_context`` appends ``game_context_available``,
    ``game_spread_home``, and ``game_total_points``.
    """

    time_point_mode: str
    objective: str
    combo_mode: str
    include_game_context: bool

    def __post_init__(self) -> None:
        if self.time_point_mode not in _TIME_POINT_MODES:
            raise ValueError(f"time_point_mode must be one of {_TIME_POINT_MODES}")
        if self.objective not in _OBJECTIVES:
            raise ValueError(f"objective must be one of {_OBJECTIVES}")
        if self.combo_mode not in _COMBO_MODES:
            raise ValueError(f"combo_mode must be one of {_COMBO_MODES}")
        if type(self.include_game_context) is not bool:
            raise ValueError("include_game_context must be a bool")

    @property
    def variant_id(self) -> str:
        """Stable id, unique across ``ALL_VARIANTS``."""
        context = "game_context" if self.include_game_context else "box_only"
        return f"{self.time_point_mode}.{self.objective}.{self.combo_mode}.{context}"


def _build_variants() -> tuple[VariantSpec, ...]:
    variants: list[VariantSpec] = []
    for time_point_mode in _TIME_POINT_MODES:
        for objective in _OBJECTIVES:
            for combo_mode in _COMBO_MODES:
                for include_game_context in (False, True):
                    variants.append(
                        VariantSpec(
                            time_point_mode,
                            objective,
                            combo_mode,
                            include_game_context,
                        )
                    )
    return tuple(variants)


ALL_VARIANTS: tuple[VariantSpec, ...] = _build_variants()


@dataclass(frozen=True, slots=True)
class CandidateSpec:
    """One walk-forward candidate: family, variant, hyperparameters, and half-life.

    ``half_life_years`` weights older seasons down while fitting a validation
    fold. ``None`` gives every training row the same weight. A provided value
    must be a positive finite number of years.
    """

    family: str
    variant: VariantSpec
    hyperparams: Mapping[str, object]
    half_life_years: float | None = None

    def __post_init__(self) -> None:
        require_family(self.family)
        if not isinstance(self.variant, VariantSpec):
            raise ValueError("variant must be a VariantSpec")
        object.__setattr__(self, "hyperparams", MappingProxyType(dict(self.hyperparams)))
        if self.half_life_years is None:
            return
        number = self.half_life_years
        if isinstance(number, bool) or not isinstance(number, int | float):
            raise ValueError("half_life_years must be a positive finite float")
        if not math.isfinite(float(number)) or float(number) <= 0:
            raise ValueError("half_life_years must be a positive finite float")


@dataclass(frozen=True, slots=True)
class EvalPoint:
    """One historical cutoff: build features at ``as_of`` for this game and snapshot."""

    game_id: int
    snapshot_point: str
    as_of: datetime


@dataclass(frozen=True, slots=True)
class LabeledRow:
    """One player-game-market row with point-in-time features and a realized total.

    ``features`` is the feature map for ``market``. ``component_features``
    holds the same kind of map for each component market when ``market`` is a
    combo. ``components`` holds the box-score pieces of ``actual``. ``line``
    is the median prop line when one was visible at ``as_of``. It is used
    only when scoring hit rate, and it may be missing.
    """

    game_id: int
    player_id: int
    market: str
    snapshot_point: str
    season: str
    tip_utc: datetime
    as_of: datetime
    game_date_et: object
    line: float | None
    actual: float
    minutes: float
    features: Mapping[str, float]
    component_features: Mapping[str, Mapping[str, float]]
    components: Mapping[str, float]

    def __post_init__(self) -> None:
        object.__setattr__(self, "features", _freeze_features(self.features))
        object.__setattr__(
            self,
            "component_features",
            MappingProxyType(
                {name: _freeze_features(values) for name, values in self.component_features.items()}
            ),
        )
        object.__setattr__(self, "components", MappingProxyType(dict(self.components)))


def _freeze_features(values: Mapping[str, float]) -> Mapping[str, float]:
    """Keep a compact map when every feature name is present."""
    if isinstance(values, FeatureMap):
        return values
    if set(values) == set(FEATURE_NAMES):
        return FeatureMap.from_mapping(values)
    return MappingProxyType(dict(values))
