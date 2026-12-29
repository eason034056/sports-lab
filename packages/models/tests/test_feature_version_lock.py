"""A model loads only with the feature version it was trained on."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest
from features import contract
from models import VariantSpec, fit_model, load_model, save_model
from models.artifacts import LocalArtifactStore
from rows import signal_rows

LAST_COMMIT_ON_VERSION_1 = "d99d63ad62c9574a74987720a09b156da45c218a"
GAME_CLUB_TRAINING_COMMIT = "02e5774da9cd6f4e9c1e345bb46bc5d47861b460"


def _save(tmp_path: Path, *, code_sha: str = "lock") -> tuple[LocalArtifactStore, str, Path]:
    store = LocalArtifactStore(tmp_path)
    model = fit_model(
        signal_rows(),
        market="pts",
        family="lightgbm",
        variant=VariantSpec("pooled", "mean", "direct", False),
        hyperparams={"n_estimators": 4, "max_depth": 2, "min_child_samples": 1},
        trained_through=date(2024, 4, 15),
        code_sha=code_sha,
        version="pts-lock",
    )
    uri = save_model(model, store, "bundle")
    return store, uri, tmp_path / "bundle" / "manifest.json"


def _remove_version(manifest_path: Path) -> None:
    manifest = json.loads(manifest_path.read_text())
    manifest.pop("feature_version", None)
    manifest_path.write_text(json.dumps(manifest))


def test_a_saved_model_records_its_feature_version(tmp_path: Path) -> None:
    _store, _uri, manifest_path = _save(tmp_path)

    assert json.loads(manifest_path.read_text())["feature_version"] == contract.FEATURE_VERSION


@pytest.mark.parametrize("step", [-1, 1])
def test_a_model_from_another_feature_version_is_refused(tmp_path: Path, step: int) -> None:
    store, uri, manifest_path = _save(tmp_path)
    trained_on = contract.FEATURE_VERSION + step
    manifest = json.loads(manifest_path.read_text())
    manifest_path.write_text(json.dumps({**manifest, "feature_version": trained_on}))

    with pytest.raises(ValueError, match=f"pts-lock was trained on feature version {trained_on}"):
        load_model(store, uri)


def test_a_model_without_a_version_counts_as_version_1(tmp_path: Path) -> None:
    store, uri, manifest_path = _save(tmp_path, code_sha=LAST_COMMIT_ON_VERSION_1)
    _remove_version(manifest_path)

    with pytest.raises(ValueError, match="trained on feature version 1"):
        load_model(store, uri)


def test_the_game_club_models_count_as_version_2(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, uri, manifest_path = _save(tmp_path, code_sha=GAME_CLUB_TRAINING_COMMIT)
    _remove_version(manifest_path)

    monkeypatch.setattr("models.artifacts.FEATURE_VERSION", 2)
    assert load_model(store, uri).version == "pts-lock"

    monkeypatch.setattr("models.artifacts.FEATURE_VERSION", 3)
    with pytest.raises(ValueError, match="trained on feature version 2"):
        load_model(store, uri)
