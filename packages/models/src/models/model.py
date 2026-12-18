"""Fit a market model and restore it from a bundle.

``sum_components`` trains one model per component market and adds the
predictions. A single-stat market trains on that stat directly. ``per_snapshot``
keeps a separate model for each snapshot that appears in the training rows.
``pooled`` adds ``snapshot_hours_before_tip`` and trains one model.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from datetime import date, datetime

from features.contract import MARKET_COMPONENTS, assert_line_free

from models.artifacts import load_bundle, save_bundle
from models.contract import VariantSpec, require_family, require_market
from models.estimators import BoosterModel, relative_model_path, require_hyperparams
from models.matrix import design_matrix, feature_columns, feature_hash


class TrainedModel:
    """A fitted market model. ``predict`` returns one finite float per row."""

    def __init__(
        self,
        *,
        version: str,
        market: str,
        family: str,
        variant: VariantSpec,
        hyperparams: Mapping[str, object],
        feature_names: tuple[str, ...],
        trained_through: date,
        code_sha: str,
        submodels: Mapping[tuple[str, str], BoosterModel],
    ) -> None:
        self.version = version
        self.market = market
        self.family = family
        self.variant = variant
        self.hyperparams = dict(hyperparams)
        self.feature_names = feature_names
        self.feature_hash = feature_hash(feature_names)
        self.trained_through = trained_through
        self.code_sha = code_sha
        self.submodels = dict(submodels)

    def predict(
        self,
        rows: Sequence[object],
        game_context: Mapping[int, Mapping[str, float]] | None = None,
    ) -> tuple[float, ...]:
        """Score ``rows``. The line is ignored. Banned feature names raise."""
        assert_line_free(self.feature_names)
        _reject_foreign_rows(rows, self.market)
        outputs: list[float] = []
        for row in rows:
            outputs.append(self._predict_row(row, game_context))
        return tuple(outputs)

    def _predict_row(self, row: object, game_context) -> float:
        components = MARKET_COMPONENTS[self.market]
        if self.variant.combo_mode == "sum_components" and len(components) > 1:
            total = 0.0
            for component in components:
                try:
                    features = row.component_features[component]  # type: ignore[attr-defined]
                except KeyError as exc:
                    raise ValueError(f"missing component features for {component}") from exc
                total += self._predict_slot(row, features, component, game_context)
            return _finite(total)
        return self._predict_slot(row, row.features, "", game_context)  # type: ignore[attr-defined]

    def _predict_slot(self, row, features, component: str, game_context) -> float:
        snapshot = row.snapshot_point if self.variant.time_point_mode == "per_snapshot" else ""
        try:
            booster = self.submodels[(component, snapshot)]
        except KeyError as exc:
            raise ValueError(f"no model for snapshot {row.snapshot_point}") from exc
        matrix = design_matrix([row], self.variant, lambda _row: features, game_context)
        value = float(booster.predict(matrix)[0])
        return _finite(value)


def fit_model(
    rows: Sequence[object],
    *,
    market: str,
    family: str,
    variant: VariantSpec,
    hyperparams: Mapping[str, object] | None = None,
    game_context: Mapping[int, Mapping[str, float]] | None = None,
    sample_weight: Sequence[float] | None = None,
    trained_through: date,
    code_sha: str,
    version: str,
) -> TrainedModel:
    """Fit ``variant`` on ``rows`` for one market. Feature names are line-free."""
    market = require_market(market)
    family = require_family(family)
    settings = require_hyperparams(hyperparams or {})
    ordered, weights = _prepare_rows(rows, market, sample_weight)
    if not ordered:
        raise ValueError("no training rows")
    names = feature_columns(variant)
    assert_line_free(names)
    submodels: dict[tuple[str, str], BoosterModel] = {}
    components = _component_slots(market, variant)
    for component in components:
        groups = _groups(ordered, weights, variant)
        for snapshot, (group_rows, group_weight) in groups.items():
            target = _targets(group_rows, component)
            matrix = design_matrix(
                group_rows,
                variant,
                lambda row, component=component: _base_features(row, component),
                game_context,
            )
            submodels[(component, snapshot)] = BoosterModel.train(
                family,
                variant.objective,
                settings,
                matrix,
                target,
                group_weight,
            )
    if not submodels:
        raise ValueError("no training rows")
    return TrainedModel(
        version=version,
        market=market,
        family=family,
        variant=variant,
        hyperparams=settings,
        feature_names=names,
        trained_through=_as_date(trained_through),
        code_sha=code_sha,
        submodels=submodels,
    )


def save_model(model: TrainedModel, store, key: str) -> str:
    """Write ``model`` through ``store`` and return the manifest URI."""
    files: dict[str, bytes] = {}
    entries: list[dict[str, object]] = []
    for (component, snapshot), booster in _ordered_submodels(model):
        path = relative_model_path(model.family, component, snapshot)
        files[path] = booster.dump()
        entries.append(
            {
                "path": path,
                "snapshot_point": snapshot or None,
                "component": component or None,
            }
        )
    return save_bundle(
        store,
        key,
        files,
        {
            "version": model.version,
            "market": model.market,
            "family": model.family,
            "variant": {
                "time_point_mode": model.variant.time_point_mode,
                "objective": model.variant.objective,
                "combo_mode": model.variant.combo_mode,
                "include_game_context": model.variant.include_game_context,
            },
            "feature_names": list(model.feature_names),
            "feature_hash": model.feature_hash,
            "trained_through": model.trained_through.isoformat(),
            "code_sha": model.code_sha,
            "hyperparams": model.hyperparams,
            "snapshot_models": entries,
        },
    )


def load_model(store, uri: str) -> TrainedModel:
    """Load a bundle and check every model-file checksum."""
    manifest, files = load_bundle(store, uri)
    variant = VariantSpec(
        manifest["variant"]["time_point_mode"],
        manifest["variant"]["objective"],
        manifest["variant"]["combo_mode"],
        manifest["variant"]["include_game_context"],
    )
    names = tuple(manifest["feature_names"])
    submodels: dict[tuple[str, str], BoosterModel] = {}
    for entry in manifest["snapshot_models"]:
        component = entry["component"] or ""
        snapshot = entry["snapshot_point"] or ""
        submodels[(component, snapshot)] = BoosterModel.load(
            manifest["family"],
            variant.objective,
            manifest["hyperparams"],
            files[entry["path"]],
        )
    return TrainedModel(
        version=manifest["version"],
        market=manifest["market"],
        family=manifest["family"],
        variant=variant,
        hyperparams=manifest["hyperparams"],
        feature_names=names,
        trained_through=date.fromisoformat(manifest["trained_through"]),
        code_sha=manifest["code_sha"],
        submodels=submodels,
    )


def _component_slots(market: str, variant: VariantSpec) -> tuple[str, ...]:
    components = MARKET_COMPONENTS[market]
    if variant.combo_mode == "sum_components" and len(components) > 1:
        return components
    return ("",)


def _groups(rows, weights, variant: VariantSpec):
    grouped: dict[str, tuple[list[object], list[float] | None]] = {}
    if variant.time_point_mode == "per_snapshot":
        keys = sorted({row.snapshot_point for row in rows})
    else:
        keys = [""]
    for key in keys:
        if key == "":
            chosen = list(range(len(rows)))
        else:
            chosen = [index for index, row in enumerate(rows) if row.snapshot_point == key]
        if not chosen:
            continue
        group_rows = [rows[index] for index in chosen]
        group_weight = None if weights is None else [weights[index] for index in chosen]
        grouped[key] = (group_rows, group_weight)
    return grouped


def _targets(rows, component: str) -> list[float]:
    if component == "":
        return [float(row.actual) for row in rows]
    values: list[float] = []
    for row in rows:
        try:
            values.append(float(row.components[component]))
        except KeyError as exc:
            raise ValueError(f"missing component actual for {component}") from exc
    return values


def _base_features(row, component: str):
    if component == "":
        return row.features
    try:
        return row.component_features[component]
    except KeyError as exc:
        raise ValueError(f"missing component features for {component}") from exc


def _prepare_rows(rows, market: str, sample_weight):
    materialized = list(rows)
    _reject_foreign_rows(materialized, market)
    if sample_weight is not None and len(sample_weight) != len(materialized):
        raise ValueError("sample_weight must match the training rows")
    paired = list(zip(materialized, sample_weight or [None] * len(materialized), strict=True))
    paired.sort(key=lambda item: _sort_key(item[0]))
    ordered = [item[0] for item in paired]
    weights = None if sample_weight is None else [float(item[1]) for item in paired]
    return ordered, weights


def _sort_key(row) -> tuple:
    return (row.tip_utc, row.game_id, row.player_id, row.snapshot_point)


def _reject_foreign_rows(rows, market: str) -> None:
    for row in rows:
        if row.market != market:
            raise ValueError(f"row market {row.market} does not match {market}")


def _ordered_submodels(model: TrainedModel):
    components = _component_slots(model.market, model.variant)
    if model.variant.time_point_mode == "per_snapshot":
        snapshots = ["12h", "6h", "3h", "1h"]
    else:
        snapshots = [""]
    ordered = []
    for component in components:
        for snapshot in snapshots:
            booster = model.submodels.get((component, snapshot))
            if booster is not None:
                ordered.append(((component, snapshot), booster))
    return ordered


def _as_date(value: date) -> date:
    if isinstance(value, datetime):
        return value.date()
    if type(value) is date:
        return value
    raise ValueError("trained_through must be a date")


def _finite(value: float) -> float:
    if not math.isfinite(value):
        raise ValueError("prediction is not finite")
    return float(value)
