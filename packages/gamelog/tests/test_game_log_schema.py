"""Published JSON matches the frontend game-log schema and the manifest schema."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from gamelog.publish import build_manifest
from gamelog.schema import (
    GameLogSchemaError,
    validate_manifest,
    validate_team_log,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
WEB_FIXTURE = REPO_ROOT / "apps" / "web" / "tests" / "fixtures" / "synthetic" / "gamelog.json"


def test_the_frontend_sample_game_log_validates() -> None:
    """The Event page fixture is a legal team file, including sample: true."""
    document = json.loads(WEB_FIXTURE.read_text())
    validate_team_log(document)
    assert document["team"] == "NYK"
    assert document["players"][0]["games"][0]["stats"]["fg3m"] == 3


def test_unknown_keys_and_positions_are_rejected() -> None:
    """Strict objects keep p_over and a non-BDL position out of the file."""
    document = json.loads(WEB_FIXTURE.read_text())
    extra = dict(document)
    extra["p_over"] = 0.5
    with pytest.raises(GameLogSchemaError, match="p_over"):
        validate_team_log(extra)
    bad_position = json.loads(WEB_FIXTURE.read_text())
    bad_position["players"][0]["position"] = "SG"
    with pytest.raises(GameLogSchemaError):
        validate_team_log(bad_position)


def test_manifest_requires_the_thirty_clubs_and_versioned_paths() -> None:
    """The pointer lists every club and a path under v/<version>/."""
    manifest = build_manifest("v1", "2026-11-11")
    validate_manifest(manifest)
    broken = dict(manifest)
    broken["teams"] = list(manifest["teams"])[:-1] + ["XXX"]
    with pytest.raises(GameLogSchemaError):
        validate_manifest(broken)
    shifted = json.loads(json.dumps(manifest))
    shifted["files"]["NYK"] = "gamelog/NYK.json"
    with pytest.raises(GameLogSchemaError, match="files.NYK"):
        validate_manifest(shifted)
