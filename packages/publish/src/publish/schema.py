"""JSON Schema for the published slates, game snapshot files, and gate report."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from typing import Any

from db.constants import MARKETS, SNAPSHOT_POINTS
from jsonschema import Draft202012Validator

_POSITIONS = ("G", "F", "C", "G-F", "F-C")

_NULLABLE_NUMBER = {"type": ["number", "null"]}

_BOOK_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["bookmaker", "line", "over_odds", "under_odds"],
    "properties": {
        "bookmaker": {"type": "string", "minLength": 1},
        "line": _NULLABLE_NUMBER,
        "over_odds": {"type": ["integer", "null"]},
        "under_odds": {"type": ["integer", "null"]},
    },
}

_PROP_FIELDS: dict[str, Any] = {
    "prop_id": {"type": "string", "minLength": 1},
    "game_id": {"type": "string", "minLength": 1},
    "snapshot_point": {"type": "string", "enum": list(SNAPSHOT_POINTS)},
    "player": {"type": "string", "minLength": 1},
    "team": {"type": "string", "minLength": 1},
    "position": {"type": "string", "enum": list(_POSITIONS)},
    "market": {"type": "string", "enum": list(MARKETS)},
    "prediction": {"type": "number"},
    "line": _NULLABLE_NUMBER,
    "edge": _NULLABLE_NUMBER,
    "gate_open": {"type": "boolean"},
    "l10_hits": {"type": "integer", "minimum": 0},
    "l10_pushes": {"type": "integer", "minimum": 0},
    "l10_n": {"type": "integer", "minimum": 0},
    "std_10": {"type": ["number", "null"], "minimum": 0},
    "as_of": {"type": "string", "minLength": 1},
}

_SLATE_PROP: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": list(_PROP_FIELDS),
    "properties": dict(_PROP_FIELDS),
}

_GAME_PROP: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": [*list(_PROP_FIELDS), "books"],
    "properties": {**_PROP_FIELDS, "books": {"type": "array", "items": _BOOK_SCHEMA}},
}

_FORM_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": [
        "player",
        "market",
        "as_of",
        "line",
        "l10_hits",
        "l10_unders",
        "l10_pushes",
        "l10_n",
        "average",
        "delta",
        "form",
    ],
    "properties": {
        "player": {"type": "string", "minLength": 1},
        "market": {"type": "string", "enum": list(MARKETS)},
        "as_of": {"type": "string", "minLength": 1},
        "line": _NULLABLE_NUMBER,
        "l10_hits": {"type": "integer", "minimum": 0},
        "l10_unders": {"type": "integer", "minimum": 0},
        "l10_pushes": {"type": "integer", "minimum": 0},
        "l10_n": {"type": "integer", "minimum": 0},
        "average": _NULLABLE_NUMBER,
        "delta": _NULLABLE_NUMBER,
        "form": {"type": "string", "minLength": 1},
    },
}

_GAME_CARD: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["game_id", "away_abbr", "home_abbr", "away_name", "home_name", "tip_et"],
    "properties": {
        "game_id": {"type": "string", "minLength": 1},
        "away_abbr": {"type": "string", "minLength": 1},
        "home_abbr": {"type": "string", "minLength": 1},
        "away_name": {"type": "string", "minLength": 1},
        "home_name": {"type": "string", "minLength": 1},
        "tip_et": {"type": "string", "minLength": 1},
    },
}

_FRESHNESS: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["kind"],
    "properties": {"kind": {"type": "string", "enum": ["fresh"]}},
}

SLATE_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "required": ["date_et", "as_of", "freshness", "games", "props"],
    "properties": {
        "date_et": {"type": "string", "format": "date"},
        "as_of": {"type": "string", "minLength": 1},
        "freshness": _FRESHNESS,
        "games": {"type": "array", "minItems": 1, "items": _GAME_CARD},
        "props": {"type": "array", "items": _SLATE_PROP},
    },
}

GAME_POINT_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "required": [
        "game_id",
        "date_et",
        "snapshot_point",
        "as_of",
        "freshness",
        "away_abbr",
        "home_abbr",
        "away_name",
        "home_name",
        "tip_et",
        "props",
        "form",
    ],
    "properties": {
        "game_id": {"type": "string", "minLength": 1},
        "date_et": {"type": "string", "format": "date"},
        "snapshot_point": {"type": "string", "enum": list(SNAPSHOT_POINTS)},
        "as_of": {"type": "string", "minLength": 1},
        "freshness": _FRESHNESS,
        "away_abbr": {"type": "string", "minLength": 1},
        "home_abbr": {"type": "string", "minLength": 1},
        "away_name": {"type": "string", "minLength": 1},
        "home_name": {"type": "string", "minLength": 1},
        "tip_et": {"type": "string", "minLength": 1},
        "props": {"type": "array", "items": _GAME_PROP},
        "form": {"type": "array", "items": _FORM_SCHEMA},
    },
}

_GATE_CELL: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["market", "snapshot_point", "passed", "n", "hit_rate"],
    "properties": {
        "market": {"type": "string", "enum": list(MARKETS)},
        "snapshot_point": {"type": "string", "enum": list(SNAPSHOT_POINTS)},
        "passed": {"type": "boolean"},
        "n": {"type": "integer", "minimum": 0},
        "hit_rate": _NULLABLE_NUMBER,
    },
}

GATE_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "required": ["sample", "as_of", "cells"],
    "properties": {
        "sample": {"const": False},
        "as_of": {"type": "string", "minLength": 1},
        "cells": {"type": "array", "items": _GATE_CELL},
    },
}

_SLATE_VALIDATOR = Draft202012Validator(
    SLATE_SCHEMA,
    format_checker=Draft202012Validator.FORMAT_CHECKER,
)
_GAME_VALIDATOR = Draft202012Validator(
    GAME_POINT_SCHEMA,
    format_checker=Draft202012Validator.FORMAT_CHECKER,
)
_GATE_VALIDATOR = Draft202012Validator(GATE_SCHEMA)


class PublishSchemaError(ValueError):
    """A slate or game snapshot does not match the published contract."""


def validate_slate(document: Mapping[str, Any]) -> None:
    """Raise ``PublishSchemaError`` when ``document`` is not a slate."""
    _raise(_SLATE_VALIDATOR, document, "slate")
    _reject_probability(document)


def validate_game_point(document: Mapping[str, Any]) -> None:
    """Raise ``PublishSchemaError`` when ``document`` is not a game snapshot."""
    _raise(_GAME_VALIDATOR, document, "game")
    _reject_probability(document)
    for item in document["form"]:
        prop = next(
            (
                row
                for row in document["props"]
                if row["player"] == item["player"] and row["market"] == item["market"]
            ),
            None,
        )
        if prop is None:
            raise PublishSchemaError("form row has no matching prop")
        if item["as_of"] != prop["as_of"] or item["line"] != prop["line"]:
            raise PublishSchemaError("form as_of and line must match the prediction")


def validate_gate(document: Mapping[str, Any]) -> None:
    """Raise ``PublishSchemaError`` unless every market and point appears once."""
    _raise(_GATE_VALIDATOR, document, "gate")
    listed = Counter((cell["market"], cell["snapshot_point"]) for cell in document["cells"])
    for market in MARKETS:
        for point in SNAPSHOT_POINTS:
            if listed[(market, point)] != 1:
                raise PublishSchemaError(f"gate must list {market} {point} exactly once")


def _reject_probability(document: Mapping[str, Any]) -> None:
    blob = str(document)
    if "p_over" in blob:
        raise PublishSchemaError("p_over is not part of the published contract")


def _raise(validator: Draft202012Validator, instance: Mapping[str, Any], label: str) -> None:
    errors = sorted(validator.iter_errors(instance), key=lambda item: list(item.absolute_path))
    if not errors:
        return
    first = errors[0]
    location = ".".join(str(part) for part in first.absolute_path) or label
    raise PublishSchemaError(f"{label} {location}: {first.message}")
