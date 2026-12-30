"""Store the rows, lines, and quotes of one market once, then read them back.

A bundle is a ``manifest.json`` plus one compressed numpy file, written with
the artifact stores in ``models.artifacts``. Loading returns exactly what was
stored. It refuses a file whose checksum does not match and data built with
another ``FEATURE_VERSION`` or another list of feature names. Saving refuses
2025-26 and later seasons, which are kept for exams.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from io import BytesIO
from itertools import islice
from typing import Any

import numpy as np
from db.median import VendorQuote
from features.contract import FEATURE_NAMES, FEATURE_VERSION, MARKET_COMPONENTS, FeatureMap
from models.artifacts import ArtifactIntegrityError, FeatureVersionError
from models.contract import LabeledRow
from models.matrix import feature_hash

from backtest.exam import HOLDOUT_SEASON
from backtest.roi import QuoteKey

_DATA_FILE = "data.npz"
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_MICROSECOND = timedelta(microseconds=1)


@dataclass(frozen=True, slots=True)
class PreparedMarket:
    """Everything a measurement of one market reads.

    ``code_sha`` is the commit that built the rows and ``read_on`` is the day
    they were read from the database.
    """

    market: str
    code_sha: str
    read_on: date
    rows: tuple[LabeledRow, ...]
    lines: Mapping[QuoteKey, float]
    quotes: Mapping[QuoteKey, Sequence[VendorQuote]]


def save_prepared(store: Any, key: str, prepared: PreparedMarket) -> str:
    """Write one bundle under ``key`` and return its manifest URI."""
    exams = sorted({row.season for row in prepared.rows if row.season >= HOLDOUT_SEASON})
    if exams:
        raise ValueError(f"exam seasons cannot be stored: {', '.join(exams)}")
    markets = {row.market for row in prepared.rows}
    markets |= {market for _, _, market, _ in (*prepared.lines, *prepared.quotes)}
    strangers = sorted(markets - {prepared.market})
    if strangers:
        raise ValueError(f"{prepared.market} data also holds {', '.join(strangers)}")
    buffer = BytesIO()
    np.savez_compressed(
        buffer,
        market=np.array(prepared.market),
        code_sha=np.array(prepared.code_sha),
        read_on=np.array(prepared.read_on, dtype="datetime64[D]"),
        **_row_columns(prepared.market, prepared.rows),
        **_key_columns("line", prepared.lines),
        line_value=np.array(list(prepared.lines.values()), dtype=np.float64),
        **_quote_columns(prepared.quotes),
    )
    payload = buffer.getvalue()
    manifest = {
        "schema_version": 1,
        "feature_version": FEATURE_VERSION,
        "feature_hash": feature_hash(FEATURE_NAMES),
        "checksums": {_DATA_FILE: hashlib.sha256(payload).hexdigest()},
    }
    encoded = json.dumps(manifest, indent=2, sort_keys=True).encode()
    return store.write_files(key, {_DATA_FILE: payload, "manifest.json": encoded})


def load_prepared(store: Any, uri: str) -> PreparedMarket:
    """Return the stored market after version and checksum checks.

    An S3 client raises its own error type. It becomes an ``OSError`` that
    names ``uri``.
    """
    files = _read_files(store, uri)
    try:
        manifest = json.loads(files["manifest.json"])
    except (KeyError, json.JSONDecodeError) as exc:
        raise ArtifactIntegrityError(f"{uri} is missing or not valid JSON") from exc
    if manifest.get("feature_version") != FEATURE_VERSION:
        raise FeatureVersionError(
            f"{uri} was built with feature version {manifest.get('feature_version')}, "
            f"but this code builds version {FEATURE_VERSION}"
        )
    if manifest.get("feature_hash") != feature_hash(FEATURE_NAMES):
        raise FeatureVersionError(f"{uri} was built with other feature names or another order")
    payload = files.get(_DATA_FILE, b"")
    if hashlib.sha256(payload).hexdigest() != manifest["checksums"][_DATA_FILE]:
        raise ArtifactIntegrityError(f"checksum mismatch for {_DATA_FILE} of {uri}")
    with np.load(BytesIO(payload), allow_pickle=False) as data:
        market = data["market"].item()
        return PreparedMarket(
            market=market,
            code_sha=data["code_sha"].item(),
            read_on=data["read_on"].item(),
            rows=tuple(_rows(market, data)),
            lines=dict(zip(_keys("line", market, data), data["line_value"].tolist(), strict=True)),
            quotes=_quotes(market, data),
        )


def copy_prepared(source: Any, uri: str, target: Any, key: str) -> str:
    """Copy one bundle unchanged into ``target`` and return its new manifest URI."""
    return target.write_files(key, _read_files(source, uri))


def _read_files(store: Any, uri: str) -> dict[str, bytes]:
    try:
        return store.read_files(uri)
    except Exception as exc:
        if not hasattr(exc, "response"):
            raise
        raise OSError(f"cannot read {uri}: {exc}") from exc


def _row_columns(market: str, rows: Sequence[LabeledRow]) -> dict[str, np.ndarray]:
    names = MARKET_COMPONENTS[market]
    columns = {
        **_key_columns("row", [(r.game_id, r.player_id, r.market, r.snapshot_point) for r in rows]),
        "season": np.array([row.season for row in rows], dtype=np.str_),
        "tip_utc": _instants(row.tip_utc for row in rows),
        "as_of": _instants(row.as_of for row in rows),
        "game_date_et": np.array([row.game_date_et for row in rows], dtype="datetime64[D]"),
        "seen_line": _optional(row.line for row in rows),
        "actual": np.array([row.actual for row in rows], dtype=np.float64),
        "minutes": np.array([row.minutes for row in rows], dtype=np.float64),
        "features": _matrix([row.features for row in rows], FEATURE_NAMES),
        "components": _matrix([row.components for row in rows], names),
        "has_component_features": np.array(
            [bool(row.component_features) for row in rows], dtype=np.bool_
        ),
    }
    split = [row.component_features for row in rows if row.component_features]
    for name in names if split else ():
        columns[f"features_{name}"] = _matrix([maps[name] for maps in split], FEATURE_NAMES)
    return columns


def _rows(market: str, data: Mapping[str, np.ndarray]) -> Iterator[LabeledRow]:
    names = MARKET_COMPONENTS[market]
    has_split = data["has_component_features"]
    split = {name: _feature_maps(data[f"features_{name}"]) for name in names if has_split.any()}
    for key, season, tip, as_of, day, line, actual, minutes, features, parts, whole in zip(
        _keys("row", market, data),
        data["season"].tolist(),
        data["tip_utc"].tolist(),
        data["as_of"].tolist(),
        data["game_date_et"].tolist(),
        data["seen_line"].tolist(),
        data["actual"].tolist(),
        data["minutes"].tolist(),
        _feature_maps(data["features"]),
        data["components"].tolist(),
        has_split.tolist(),
        strict=True,
    ):
        yield LabeledRow(
            game_id=key[0],
            player_id=key[1],
            market=market,
            snapshot_point=key[3],
            season=season,
            tip_utc=_EPOCH + tip * _MICROSECOND,
            as_of=_EPOCH + as_of * _MICROSECOND,
            game_date_et=day,
            line=_or_none(line),
            actual=actual,
            minutes=minutes,
            features=features,
            component_features=(
                {name: next(maps) for name, maps in split.items()} if whole else {}
            ),
            components=dict(zip(names, parts, strict=True)),
        )


def _quote_columns(quotes: Mapping[QuoteKey, Sequence[VendorQuote]]) -> dict[str, np.ndarray]:
    flat = [quote for group in quotes.values() for quote in group]
    return {
        **_key_columns("quote", quotes),
        "quote_count": np.array([len(group) for group in quotes.values()], dtype=np.int64),
        "vendor": np.array([quote.vendor for quote in flat], dtype=np.str_),
        "quote_line": np.array([str(quote.line) for quote in flat], dtype=np.str_),
        "over_odds": _optional(quote.over_odds for quote in flat),
        "under_odds": _optional(quote.under_odds for quote in flat),
        "bdl_overlap": np.array([quote.bdl_overlap for quote in flat], dtype=np.bool_),
    }


def _quotes(market: str, data: Mapping[str, np.ndarray]) -> dict[QuoteKey, list[VendorQuote]]:
    flat = (
        VendorQuote(vendor, Decimal(line), _odds(over), _odds(under), overlap)
        for vendor, line, over, under, overlap in zip(
            data["vendor"].tolist(),
            data["quote_line"].tolist(),
            data["over_odds"].tolist(),
            data["under_odds"].tolist(),
            data["bdl_overlap"].tolist(),
            strict=True,
        )
    )
    counts = data["quote_count"].tolist()
    return {
        key: list(islice(flat, count))
        for key, count in zip(_keys("quote", market, data), counts, strict=True)
    }


def _key_columns(prefix: str, keys: Iterable[QuoteKey]) -> dict[str, np.ndarray]:
    kept = list(keys)
    return {
        f"{prefix}_game": np.array([key[0] for key in kept], dtype=np.int64),
        f"{prefix}_player": np.array([key[1] for key in kept], dtype=np.int64),
        f"{prefix}_point": np.array([key[3] for key in kept], dtype=np.str_),
    }


def _keys(prefix: str, market: str, data: Mapping[str, np.ndarray]) -> Iterator[QuoteKey]:
    for game, player, point in zip(
        data[f"{prefix}_game"].tolist(),
        data[f"{prefix}_player"].tolist(),
        data[f"{prefix}_point"].tolist(),
        strict=True,
    ):
        yield game, player, market, point


def _instants(values: Iterable[datetime]) -> np.ndarray:
    return np.array([(value - _EPOCH) // _MICROSECOND for value in values], dtype=np.int64)


def _optional(values: Iterable[float | None]) -> np.ndarray:
    return np.array([np.nan if value is None else value for value in values], dtype=np.float64)


def _or_none(value: float) -> float | None:
    return None if math.isnan(value) else value


def _odds(value: float) -> int | None:
    return None if math.isnan(value) else int(value)


def _matrix(maps: Sequence[Mapping[str, float]], names: Sequence[str]) -> np.ndarray:
    matrix = np.empty((len(maps), len(names)), dtype=np.float64)
    for index, values in enumerate(maps):
        matrix[index] = [values[name] for name in names]
    return matrix


def _feature_maps(matrix: np.ndarray) -> Iterator[FeatureMap]:
    return (FeatureMap(values.tolist()) for values in matrix)
