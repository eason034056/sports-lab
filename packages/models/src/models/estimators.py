"""Train and restore one library booster. Files are native text, not a binary dump."""

from __future__ import annotations

import os
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path

import lightgbm as lgb
import numpy as np
import xgboost as xgb
from catboost import CatBoostRegressor, Pool

_KNOWN_HYPERPARAMS = {
    "n_estimators",
    "max_depth",
    "learning_rate",
    "random_state",
    "min_child_samples",
    "num_leaves",
    "subsample",
    "colsample_bytree",
    "reg_lambda",
    "reg_alpha",
    "l2_leaf_reg",
}
_MODEL_FILENAME = {
    "lightgbm": "model.lgb.txt",
    "xgboost": "model.xgb.json",
    "catboost": "model.cbm.json",
}


def model_filename(family: str) -> str:
    """File name used inside a bundle for ``family``."""
    return _MODEL_FILENAME[family]


def require_hyperparams(hyperparams: Mapping[str, object]) -> dict[str, object]:
    """Return a copy of ``hyperparams`` after rejecting unknown names."""
    unknown = sorted(set(hyperparams) - _KNOWN_HYPERPARAMS)
    if unknown:
        raise ValueError("unknown hyperparameter: " + ", ".join(unknown))
    return dict(hyperparams)


def relative_model_path(family: str, component: str, snapshot: str) -> str:
    """Bundle path for one submodel. Empty component or snapshot is omitted."""
    parts: list[str] = []
    if component:
        parts.extend(["components", component])
    if snapshot:
        parts.extend(["snapshots", snapshot])
    parts.append(model_filename(family))
    return "/".join(parts)


class BoosterModel:
    """One fitted library model and the hyperparameters that built it."""

    def __init__(
        self,
        family: str,
        objective: str,
        hyperparams: Mapping[str, object],
        booster: object,
    ) -> None:
        self.family = family
        self.objective = objective
        self.hyperparams = dict(hyperparams)
        self.booster = booster

    def predict(self, matrix: np.ndarray) -> np.ndarray:
        """Return one finite prediction per row."""
        if self.family == "lightgbm":
            values = self.booster.predict(matrix)  # type: ignore[attr-defined]
        elif self.family == "xgboost":
            values = self.booster.predict(xgb.DMatrix(matrix))  # type: ignore[attr-defined]
        else:
            values = self.booster.predict(matrix)  # type: ignore[attr-defined]
        return np.asarray(values, dtype=np.float64).reshape(-1)

    def dump(self) -> bytes:
        """Serialize this booster to UTF-8 text."""
        if self.family == "lightgbm":
            return self.booster.model_to_string().encode()  # type: ignore[attr-defined]
        if self.family == "xgboost":
            raw = self.booster.save_raw(raw_format="json")  # type: ignore[attr-defined]
            return bytes(raw)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "model.cbm.json"
            self.booster.save_model(str(path), format="json")  # type: ignore[attr-defined]
            return path.read_bytes()

    @classmethod
    def train(
        cls,
        family: str,
        objective: str,
        hyperparams: Mapping[str, object],
        matrix: np.ndarray,
        target: Sequence[float],
        sample_weight: Sequence[float] | None,
    ) -> BoosterModel:
        """Fit one booster. ``objective`` is ``mean`` or ``median``."""
        settings = require_hyperparams(hyperparams)
        y = np.asarray(list(target), dtype=np.float64)
        weight = None
        if sample_weight is not None:
            weight = np.asarray(list(sample_weight), dtype=np.float64)
        if family == "lightgbm":
            booster = _train_lightgbm(objective, settings, matrix, y, weight)
        elif family == "xgboost":
            booster = _train_xgboost(objective, settings, matrix, y, weight)
        elif family == "catboost":
            booster = _train_catboost(objective, settings, matrix, y, weight)
        else:
            raise ValueError(f"family must be lightgbm, xgboost, or catboost, not {family}")
        return cls(family, objective, settings, booster)

    @classmethod
    def load(
        cls,
        family: str,
        objective: str,
        hyperparams: Mapping[str, object],
        payload: bytes,
    ) -> BoosterModel:
        """Restore a booster from the bytes written by ``dump``."""
        if family == "lightgbm":
            booster = lgb.Booster(model_str=payload.decode())
        elif family == "xgboost":
            booster = xgb.Booster()
            booster.load_model(bytearray(payload))
        elif family == "catboost":
            booster = _load_catboost(payload)
        else:
            raise ValueError(f"family must be lightgbm, xgboost, or catboost, not {family}")
        return cls(family, objective, hyperparams, booster)


def _number(settings: Mapping[str, object], name: str, default: float) -> float:
    value = settings.get(name, default)
    return float(value)  # type: ignore[arg-type]


def _whole(settings: Mapping[str, object], name: str, default: int) -> int:
    value = settings.get(name, default)
    return int(value)  # type: ignore[arg-type]


def _train_lightgbm(objective, settings, matrix, target, weight):
    params: dict[str, object] = {
        "objective": "regression" if objective == "mean" else "regression_l1",
        "learning_rate": _number(settings, "learning_rate", 0.1),
        "max_depth": _whole(settings, "max_depth", 3),
        "min_data_in_leaf": _whole(settings, "min_child_samples", 20),
        "verbosity": -1,
        "deterministic": True,
        "force_row_wise": True,
        "num_threads": 1,
        "seed": _whole(settings, "random_state", 0),
        "bagging_seed": _whole(settings, "random_state", 0),
        "feature_fraction_seed": _whole(settings, "random_state", 0),
        "feature_fraction": _number(settings, "colsample_bytree", 1.0),
        "bagging_fraction": 1.0,
    }
    if "num_leaves" in settings:
        params["num_leaves"] = _whole(settings, "num_leaves", 31)
    if "subsample" in settings:
        params["bagging_fraction"] = _number(settings, "subsample", 1.0)
        params["bagging_freq"] = 1
    if "reg_lambda" in settings:
        params["lambda_l2"] = _number(settings, "reg_lambda", 0.0)
    if "reg_alpha" in settings:
        params["lambda_l1"] = _number(settings, "reg_alpha", 0.0)
    if weight is None:
        dataset = lgb.Dataset(matrix, label=target)
    else:
        dataset = lgb.Dataset(matrix, label=target, weight=weight)
    return lgb.train(params, dataset, num_boost_round=_whole(settings, "n_estimators", 100))


def _train_xgboost(objective, settings, matrix, target, weight):
    depth = _whole(settings, "max_depth", 3)
    params = {
        "objective": "reg:squarederror" if objective == "mean" else "reg:absoluteerror",
        "eta": _number(settings, "learning_rate", 0.1),
        "max_depth": depth if depth > 0 else 6,
        "seed": _whole(settings, "random_state", 0),
        "nthread": 1,
        "verbosity": 0,
    }
    if "min_child_samples" in settings:
        params["min_child_weight"] = _whole(settings, "min_child_samples", 1)
    if "subsample" in settings:
        params["subsample"] = _number(settings, "subsample", 1.0)
    if "colsample_bytree" in settings:
        params["colsample_bytree"] = _number(settings, "colsample_bytree", 1.0)
    if "reg_lambda" in settings:
        params["lambda"] = _number(settings, "reg_lambda", 1.0)
    if "reg_alpha" in settings:
        params["alpha"] = _number(settings, "reg_alpha", 0.0)
    if weight is None:
        dataset = xgb.DMatrix(matrix, label=target)
    else:
        dataset = xgb.DMatrix(matrix, label=target, weight=weight)
    return xgb.train(params, dataset, num_boost_round=_whole(settings, "n_estimators", 100))


def _train_catboost(objective, settings, matrix, target, weight):
    depth = _whole(settings, "max_depth", 3)
    params: dict[str, object] = {
        "loss_function": "RMSE" if objective == "mean" else "MAE",
        "iterations": _whole(settings, "n_estimators", 100),
        "depth": depth if depth > 0 else 6,
        "learning_rate": _number(settings, "learning_rate", 0.1),
        "random_seed": _whole(settings, "random_state", 0),
        "thread_count": 1,
        "verbose": False,
        "allow_writing_files": False,
        "min_data_in_leaf": _whole(settings, "min_child_samples", 1),
    }
    if "l2_leaf_reg" in settings:
        params["l2_leaf_reg"] = _number(settings, "l2_leaf_reg", 3.0)
    elif "reg_lambda" in settings:
        params["l2_leaf_reg"] = _number(settings, "reg_lambda", 3.0)
    if "subsample" in settings:
        params["subsample"] = _number(settings, "subsample", 1.0)
        params["bootstrap_type"] = "Bernoulli"
    model = CatBoostRegressor(**params)
    pool = Pool(matrix, target) if weight is None else Pool(matrix, target, weight=weight)
    model.fit(pool)
    _remove_catboost_dir()
    return model


def _load_catboost(payload: bytes) -> CatBoostRegressor:
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "model.cbm.json"
        path.write_bytes(payload)
        model = CatBoostRegressor()
        model.load_model(str(path), format="json")
    return model


def _remove_catboost_dir() -> None:
    path = Path(os.getcwd()) / "catboost_info"
    if path.is_dir():
        for child in sorted(path.rglob("*"), reverse=True):
            if child.is_file():
                child.unlink()
            elif child.is_dir():
                child.rmdir()
        path.rmdir()
