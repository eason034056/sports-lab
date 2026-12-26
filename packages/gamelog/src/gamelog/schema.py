"""JSON Schema for a team game log and for the manifest that points at one.

The team schema matches ``gamelogSchema`` in ``apps/web/src/lib/schema.ts``:
strict objects, the five BDL positions, the ten stat keys, a calendar
``through`` date, and a 2-4 letter club. ``sample`` is allowed and not
required, the same way the zod object defaults it when it is absent.

The manifest schema checks types. ``validate_manifest`` also checks that
``teams`` is exactly ``NBA_TEAMS`` and that each ``files`` entry points at
``v/<version>/<team>.json`` under that manifest.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from jsonschema import Draft202012Validator

from gamelog.teams import MARKETS, NBA_TEAMS, POSITIONS

_STAT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": list(MARKETS),
    "properties": {market: {"type": "number"} for market in MARKETS},
}

_GAME_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["date_et", "opponent", "home", "minutes", "stats"],
    "properties": {
        "date_et": {"type": "string", "format": "date"},
        "opponent": {"type": "string", "minLength": 1},
        "home": {"type": "boolean"},
        "minutes": {"type": "number", "minimum": 0},
        "starter": {"type": ["boolean", "null"]},
        "stats": _STAT_SCHEMA,
    },
}

_PLAYER_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["player", "position", "games"],
    "properties": {
        "player": {"type": "string", "minLength": 1},
        "position": {"type": "string", "enum": list(POSITIONS)},
        "games": {"type": "array", "items": _GAME_SCHEMA},
    },
}

TEAM_LOG_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "required": ["through", "team", "players"],
    "properties": {
        "sample": {"type": "boolean"},
        "through": {"type": "string", "format": "date"},
        "team": {"type": "string", "pattern": "^[A-Z]{2,4}$"},
        "players": {"type": "array", "items": _PLAYER_SCHEMA},
    },
}

MANIFEST_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "required": ["version", "through", "teams", "files"],
    "properties": {
        "version": {
            "type": "string",
            "pattern": "^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$",
        },
        "through": {"type": "string", "format": "date"},
        "teams": {
            "type": "array",
            "minItems": 30,
            "maxItems": 30,
            "items": {"type": "string"},
        },
        "files": {
            "type": "object",
            "additionalProperties": False,
            "minProperties": 30,
            "maxProperties": 30,
            "required": list(NBA_TEAMS),
            "properties": {team: {"type": "string", "minLength": 1} for team in NBA_TEAMS},
        },
    },
}

_TEAM_VALIDATOR = Draft202012Validator(
    TEAM_LOG_SCHEMA,
    format_checker=Draft202012Validator.FORMAT_CHECKER,
)
_MANIFEST_VALIDATOR = Draft202012Validator(
    MANIFEST_SCHEMA,
    format_checker=Draft202012Validator.FORMAT_CHECKER,
)


class GameLogSchemaError(ValueError):
    """A team file or the manifest does not match the published contract."""


def validate_team_log(document: Mapping[str, Any]) -> None:
    """Raise ``GameLogSchemaError`` when ``document`` is not a team log."""
    _raise(_TEAM_VALIDATOR, document, "team log")


def validate_manifest(manifest: Mapping[str, Any]) -> None:
    """Raise ``GameLogSchemaError`` when ``manifest`` is not the current pointer.

    After the JSON Schema check, ``teams`` must be ``NBA_TEAMS`` in that
    order and ``files[team]`` must be ``v/<version>/<team>.json``.
    """
    _raise(_MANIFEST_VALIDATOR, manifest, "manifest")
    version = manifest["version"]
    if list(manifest["teams"]) != list(NBA_TEAMS):
        raise GameLogSchemaError("manifest teams must be the thirty NBA clubs in order")
    files = manifest["files"]
    for team in NBA_TEAMS:
        expected = f"v/{version}/{team}.json"
        if files.get(team) != expected:
            raise GameLogSchemaError(f"manifest files.{team} must be {expected}")


def validate_publication(
    documents: Mapping[str, Mapping[str, Any]],
    manifest: Mapping[str, Any],
) -> None:
    """Validate every team file and the manifest before a publish swaps it.

    The team key, the document's ``team``, and the manifest ``through`` have
    to agree. A failure here means the caller has not written the manifest.
    """
    if list(documents) != list(NBA_TEAMS):
        raise GameLogSchemaError("publication must contain exactly the thirty NBA team files")
    validate_manifest(manifest)
    through = manifest["through"]
    for team in NBA_TEAMS:
        document = documents[team]
        validate_team_log(document)
        if document["team"] != team:
            raise GameLogSchemaError(f"{team} document is labeled {document['team']}")
        if document["through"] != through:
            raise GameLogSchemaError(f"{team} through does not match the manifest")


def _raise(validator: Draft202012Validator, instance: Mapping[str, Any], label: str) -> None:
    """Turn the first schema error into ``GameLogSchemaError``."""
    errors = sorted(validator.iter_errors(instance), key=lambda item: list(item.absolute_path))
    if not errors:
        return
    first = errors[0]
    location = ".".join(str(part) for part in first.absolute_path) or label
    raise GameLogSchemaError(f"{label} {location}: {first.message}")
