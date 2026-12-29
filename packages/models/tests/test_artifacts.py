"""Artifact save and load without pickle, including tamper detection."""

from __future__ import annotations

import hashlib
import json
from datetime import date
from io import BytesIO
from pathlib import Path

import pytest
from models import (
    MODEL_FAMILIES,
    VariantSpec,
    fit_model,
    load_model,
    save_model,
)
from models.artifacts import ArtifactIntegrityError, LocalArtifactStore, S3ArtifactStore
from rows import signal_rows

SMALL = {
    "n_estimators": 4,
    "max_depth": 2,
    "learning_rate": 0.5,
    "min_child_samples": 1,
    "random_state": 0,
}


class _S3Error(Exception):
    def __init__(self, status: int) -> None:
        super().__init__(status)
        self.response = {"ResponseMetadata": {"HTTPStatusCode": status}}


class _FakeS3:
    """Refuse what the training role is refused: a put without ``If-None-Match``."""

    def __init__(self) -> None:
        self.objects: dict[tuple[str, str], bytes] = {}

    def put_object(
        self, *, Bucket: str, Key: str, Body: bytes, IfNoneMatch: str | None = None
    ) -> None:
        if IfNoneMatch != "*":
            raise _S3Error(403)
        if (Bucket, Key) in self.objects:
            raise _S3Error(412)
        self.objects[(Bucket, Key)] = Body

    def get_object(self, *, Bucket: str, Key: str) -> dict[str, BytesIO]:
        return {"Body": BytesIO(self.objects[(Bucket, Key)])}


def _fit(rows, *, family: str, variant: VariantSpec, market: str):
    return fit_model(
        rows,
        market=market,
        family=family,
        variant=variant,
        hyperparams=SMALL,
        trained_through=date(2024, 4, 15),
        code_sha="artifact",
        version=f"{family}-{variant.variant_id}-{market}",
    )


def _assert_parity(model, loaded, rows) -> None:
    left = model.predict(rows)
    right = loaded.predict(rows)
    assert len(left) == len(rows)
    for original, restored in zip(left, right, strict=True):
        assert abs(original - restored) <= 1e-6


def test_each_family_round_trips_through_a_directory_outside_git(tmp_path: Path) -> None:
    store = LocalArtifactStore(tmp_path)
    rows = signal_rows()
    variant = VariantSpec("pooled", "mean", "direct", False)
    for family in MODEL_FAMILIES:
        model = _fit(rows, family=family, variant=variant, market="pts")
        uri = save_model(model, store, f"{family}-pooled")
        assert uri.startswith("file://")
        loaded = load_model(store, uri)
        _assert_parity(model, loaded, rows)
        manifest = json.loads((tmp_path / f"{family}-pooled" / "manifest.json").read_text())
        assert manifest["family"] == family
        assert manifest["market"] == "pts"
        assert manifest["feature_names"] == list(model.feature_names)
        assert manifest["feature_hash"] == model.feature_hash
        for item in manifest["snapshot_models"]:
            payload = (tmp_path / f"{family}-pooled" / item["path"]).read_bytes()
            assert hashlib.sha256(payload).hexdigest() == item["sha256"]
            assert manifest["checksums"][item["path"]] == item["sha256"]


def test_per_snapshot_and_sum_components_round_trip(tmp_path: Path) -> None:
    store = LocalArtifactStore(tmp_path)
    per_snapshot = VariantSpec("per_snapshot", "median", "direct", False)
    summed = VariantSpec("pooled", "mean", "sum_components", False)
    both = VariantSpec("per_snapshot", "mean", "sum_components", True)
    cases = (
        ("lightgbm", per_snapshot, "pts", signal_rows(snapshot_points=("12h", "6h"))),
        ("xgboost", summed, "pr", signal_rows(market="pr")),
        (
            "catboost",
            both,
            "pr",
            signal_rows(market="pr", snapshot_points=("12h", "6h")),
        ),
    )
    for family, variant, market, rows in cases:
        model = _fit(rows, family=family, variant=variant, market=market)
        uri = save_model(model, store, f"{family}-{variant.time_point_mode}-{variant.combo_mode}")
        loaded = load_model(store, uri)
        context = {
            row.game_id: {"game_spread_home": -2.5, "game_total_points": 220.0} for row in rows
        }
        if variant.include_game_context:
            original = model.predict(rows, game_context=context)
            restored = loaded.predict(rows, game_context=context)
            _assert_close(original, restored)
        else:
            _assert_parity(model, loaded, rows)
        bundle = f"{family}-{variant.time_point_mode}-{variant.combo_mode}"
        manifest_path = tmp_path / bundle / "manifest.json"
        manifest = json.loads(manifest_path.read_text())
        if variant.time_point_mode == "per_snapshot" and variant.combo_mode == "direct":
            assert len(manifest["snapshot_models"]) == 2
        if variant.combo_mode == "sum_components" and variant.time_point_mode == "pooled":
            assert len(manifest["snapshot_models"]) == 2
        if variant.combo_mode == "sum_components" and variant.time_point_mode == "per_snapshot":
            assert len(manifest["snapshot_models"]) == 4


def test_a_changed_model_file_fails_the_checksum(tmp_path: Path) -> None:
    store = LocalArtifactStore(tmp_path)
    rows = signal_rows()
    variant = VariantSpec("pooled", "mean", "direct", False)
    model = _fit(rows, family="lightgbm", variant=variant, market="pts")
    uri = save_model(model, store, "tamper")
    path = next((tmp_path / "tamper").glob("model.lgb.txt"))
    payload = bytearray(path.read_bytes())
    payload[min(80, len(payload) - 1)] ^= 0xFF
    path.write_bytes(payload)
    with pytest.raises(ArtifactIntegrityError, match="checksum"):
        load_model(store, uri)


def test_local_store_rejects_a_directory_inside_the_worktree(tmp_path: Path) -> None:
    repo = Path(__file__).resolve().parents[3]
    with pytest.raises(ValueError, match="git"):
        LocalArtifactStore(repo / "packages" / "models")
    store = LocalArtifactStore(tmp_path)
    assert store.base_dir == tmp_path.resolve()


def test_s3_store_round_trips_with_an_injected_client(tmp_path: Path) -> None:
    client = _FakeS3()
    store = S3ArtifactStore(client, "sports-lab-models", prefix="bundles")
    rows = signal_rows()
    variant = VariantSpec("pooled", "mean", "direct", False)
    model = _fit(rows, family="xgboost", variant=variant, market="pts")
    uri = save_model(model, store, "xgb-1")
    assert uri == "s3://sports-lab-models/bundles/xgb-1/manifest.json"
    loaded = load_model(store, uri)
    _assert_parity(model, loaded, rows)
    assert client.objects


def test_a_saved_model_is_never_replaced_by_another_one() -> None:
    client = _FakeS3()
    store = S3ArtifactStore(client, "sports-lab-models")
    rows = signal_rows()
    first = _fit(
        rows,
        family="lightgbm",
        variant=VariantSpec("pooled", "mean", "direct", False),
        market="pts",
    )
    uri = save_model(first, store, "run/pts/holdout")
    stored = dict(client.objects)

    other = _fit(
        rows,
        family="lightgbm",
        variant=VariantSpec("pooled", "median", "direct", False),
        market="pts",
    )
    with pytest.raises(FileExistsError, match="run/pts/holdout.*new experiment id"):
        save_model(other, store, "run/pts/holdout")

    assert {key: client.objects[key] for key in stored} == stored
    _assert_parity(first, load_model(store, uri), rows)


def test_saving_the_same_model_again_finishes_an_interrupted_upload() -> None:
    client = _FakeS3()
    store = S3ArtifactStore(client, "sports-lab-models")
    rows = signal_rows()
    model = _fit(
        rows,
        family="lightgbm",
        variant=VariantSpec("pooled", "mean", "direct", False),
        market="pts",
    )
    uri = save_model(model, store, "run/pts/holdout")
    del client.objects[("sports-lab-models", "run/pts/holdout/manifest.json")]

    assert save_model(model, store, "run/pts/holdout") == uri

    _assert_parity(model, load_model(store, uri), rows)


def test_an_upload_error_that_is_not_a_taken_key_is_raised() -> None:
    client = _FakeS3()
    store = S3ArtifactStore(client, "sports-lab-models")

    def refuse(**_kwargs: object) -> None:
        raise _S3Error(403)

    client.put_object = refuse  # type: ignore[method-assign]
    with pytest.raises(_S3Error):
        store.write_files("run", {"manifest.json": b"{}"})


def test_sources_do_not_name_pickle_or_joblib() -> None:
    src = Path(__file__).resolve().parents[1] / "src"
    text = "\n".join(path.read_text() for path in sorted(src.rglob("*.py")))
    assert "pickle" not in text
    assert "joblib" not in text
    assert "model.lgb.txt" in text
    assert "model.xgb.json" in text
    assert "model.cbm.json" in text


def _assert_close(left, right) -> None:
    for original, restored in zip(left, right, strict=True):
        assert abs(original - restored) <= 1e-6
