"""Prepared data comes back exactly as it was stored, or not at all."""

from __future__ import annotations

import json
import random
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from backtest.prepared import PreparedMarket, load_prepared, save_prepared
from botocore.exceptions import ClientError
from db.constants import SNAPSHOT_POINTS
from db.median import VendorQuote
from features.contract import FEATURE_NAMES
from models.artifacts import ArtifactIntegrityError, FeatureVersionError, LocalArtifactStore
from models.contract import LabeledRow
from rows import labeled_row


def combo_row(rng: random.Random, game: int, point: str) -> LabeledRow:
    def features() -> dict[str, float]:
        return {name: rng.gauss(0.0, 1.0) / 3 for name in FEATURE_NAMES}

    row = labeled_row(
        game_id=game,
        market="pr",
        snapshot_point=point,
        season="2024-25",
        line=None if game % 2 else 27.5,
        actual=19.0,
        minutes=31.4,
        features=features(),
        component_features={"pts": features(), "reb": features()},
        components={"pts": 12.0, "reb": 7.0},
    )
    return replace(row, as_of=row.as_of + timedelta(minutes=40 * game))


@pytest.fixture
def prepared() -> PreparedMarket:
    rng = random.Random(0)
    keys = [(game, 101, "pr", point) for game in range(1, 5) for point in SNAPSHOT_POINTS]
    quotes = [
        VendorQuote("DraftKings", Decimal("27.5"), -115, -105, bdl_overlap=True),
        VendorQuote("DraftKings", Decimal("30.5"), 210, None, bdl_overlap=True),
        VendorQuote("Pinnacle", Decimal("27.5"), None, 102, bdl_overlap=False),
    ]
    return PreparedMarket(
        market="pr",
        code_sha="abc123",
        read_on=date(2026, 12, 30),
        rows=tuple(combo_row(rng, game, point) for game, _, _, point in keys),
        lines=dict.fromkeys(keys[:9], 27.5),
        quotes={key: quotes[: 1 + index % 3] for index, key in enumerate(keys[:7])},
    )


@pytest.fixture
def store(tmp_path: Path) -> LocalArtifactStore:
    return LocalArtifactStore(tmp_path)


def test_everything_comes_back_exactly_as_it_was_stored(
    store: LocalArtifactStore, prepared: PreparedMarket
) -> None:
    assert load_prepared(store, save_prepared(store, "first/pr", prepared)) == prepared


def test_a_market_that_no_book_has_priced_comes_back_without_prices(
    store: LocalArtifactStore, prepared: PreparedMarket
) -> None:
    unpriced = replace(prepared, lines={}, quotes={})
    assert load_prepared(store, save_prepared(store, "first/pr", unpriced)) == unpriced


def test_a_combo_row_without_component_features_comes_back_without_them(
    store: LocalArtifactStore, prepared: PreparedMarket
) -> None:
    first, second, *others = prepared.rows
    mixed = replace(prepared, rows=(first, replace(second, component_features={}), *others))
    assert load_prepared(store, save_prepared(store, "first/pr", mixed)) == mixed


def test_a_row_from_another_market_is_refused(
    store: LocalArtifactStore, prepared: PreparedMarket
) -> None:
    stranger = replace(prepared.rows[0], market="pts")
    with pytest.raises(ValueError, match="pts"):
        save_prepared(store, "first/pr", replace(prepared, rows=(*prepared.rows, stranger)))


def test_a_changed_file_is_refused(
    store: LocalArtifactStore, prepared: PreparedMarket, tmp_path: Path
) -> None:
    uri = save_prepared(store, "first/pr", prepared)
    (stored,) = (path for path in tmp_path.rglob("*") if path.suffix not in ("", ".json"))
    payload = bytearray(stored.read_bytes())
    payload[len(payload) // 2] ^= 1
    stored.write_bytes(payload)
    with pytest.raises(ArtifactIntegrityError):
        load_prepared(store, uri)


def test_a_failed_read_names_the_file() -> None:
    class Refusing:
        def read_files(self, uri: str) -> dict[str, bytes]:
            error = {"Error": {"Code": "NoSuchKey", "Message": "no such key"}}
            raise ClientError(error, "GetObject")

    with pytest.raises(OSError, match="s3://models/first/pr/manifest.json.*NoSuchKey"):
        load_prepared(Refusing(), "s3://models/first/pr/manifest.json")


def test_data_built_with_other_features_is_refused(
    store: LocalArtifactStore, prepared: PreparedMarket, tmp_path: Path
) -> None:
    uri = save_prepared(store, "first/pr", prepared)
    (path,) = tmp_path.rglob("manifest.json")
    manifest = json.loads(path.read_text())
    path.write_text(json.dumps(manifest | {"feature_version": manifest["feature_version"] - 1}))
    with pytest.raises(FeatureVersionError):
        load_prepared(store, uri)


def test_data_with_features_in_another_order_is_refused(
    store: LocalArtifactStore, prepared: PreparedMarket, monkeypatch: pytest.MonkeyPatch
) -> None:
    uri = save_prepared(store, "first/pr", prepared)
    monkeypatch.setattr("backtest.prepared.FEATURE_NAMES", FEATURE_NAMES[::-1])
    with pytest.raises(FeatureVersionError):
        load_prepared(store, uri)


@pytest.mark.parametrize("text", ["{", "{}", '{"feature_version": 2, "checksums": {}}'])
def test_a_broken_manifest_is_refused_by_name(
    store: LocalArtifactStore, prepared: PreparedMarket, tmp_path: Path, text: str
) -> None:
    uri = save_prepared(store, "first/pr", prepared)
    (path,) = tmp_path.rglob("manifest.json")
    path.write_text(text)
    with pytest.raises(ArtifactIntegrityError, match="first/pr"):
        load_prepared(store, uri)


@pytest.mark.parametrize("field", ["lines", "quotes"])
def test_prices_of_a_game_without_rows_cannot_be_stored(
    store: LocalArtifactStore, prepared: PreparedMarket, field: str
) -> None:
    prices = {**getattr(prepared, field), (99, 101, "pr", "1h"): 27.5 if field == "lines" else []}
    with pytest.raises(ValueError, match="99"):
        save_prepared(store, "first/pr", replace(prepared, **{field: prices}))


@pytest.mark.parametrize("season", ["2025-26", "2026-27"])
def test_an_exam_season_cannot_be_stored(
    store: LocalArtifactStore, prepared: PreparedMarket, tmp_path: Path, season: str
) -> None:
    exam = replace(prepared.rows[0], season=season)
    with pytest.raises(ValueError, match=season):
        save_prepared(store, "first/pr", replace(prepared, rows=(*prepared.rows, exam)))
    assert not [path for path in tmp_path.rglob("*") if path.is_file()]
