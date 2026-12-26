"""SPO-216: traded-player gamelog rows may list the current club as opponent."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from publish.invariants import NBA_TEAM_SET, check_published
from test_spo215_post_publish_invariants import (
    AWAY,
    HOME,
    _counting_games,
    _player_log,
    _prop,
    _result_map,
    _write_json,
    write_clean_tree,
)

TRADED_PLAYER = "Jordan Poole"


def _public(root: Path) -> Path:
    return root / "data" / "v1" / "public"


def _home_log_path(root: Path) -> Path:
    return _public(root) / "latest" / "gamelog" / f"{HOME}.json"


def _pretrade_games_against_current_club() -> list[dict[str, Any]]:
    """Current-season rows for a player who joined HOME after facing HOME."""
    rows = _counting_games(10, opponent=AWAY)
    rows[0]["opponent"] = HOME
    rows[0]["home"] = False
    rows[3]["opponent"] = HOME
    rows[3]["home"] = True
    return rows


def _write_traded_player_tree(root: Path) -> list[dict[str, Any]]:
    write_clean_tree(root)
    games = _pretrade_games_against_current_club()
    public = _public(root)
    slate = json.loads((public / "latest" / "slate.json").read_text(encoding="utf-8"))
    slate["props"].append(_prop(TRADED_PLAYER, HOME, games))
    _write_json(public / "latest" / "slate.json", slate)
    log_path = _home_log_path(root)
    document = json.loads(log_path.read_text(encoding="utf-8"))
    document["players"].append(_player_log(TRADED_PLAYER, games))
    _write_json(log_path, document)
    return games


def test_pretrade_game_against_current_club_passes_spo213(tmp_path: Path) -> None:
    """SPO-213 groups a traded player under players.team_id and keeps every game.

    A pre-trade box against the current club therefore has opponent == team.
    That row is valid when opponent is a known NBA abbreviation.
    """
    games = _write_traded_player_tree(tmp_path)
    assert HOME in NBA_TEAM_SET
    assert any(game["opponent"] == HOME for game in games)
    report = check_published(directory=tmp_path)
    spo213 = _result_map(report)["SPO-213"]
    assert spo213["passed"] is True, spo213["failures"]
    assert report["ok"] is True


def test_unknown_opponent_abbreviation_fails_spo213(tmp_path: Path) -> None:
    write_clean_tree(tmp_path)
    path = _home_log_path(tmp_path)
    document = json.loads(path.read_text(encoding="utf-8"))
    document["players"][0]["games"][0]["opponent"] = "XXX"
    _write_json(path, document)
    report = check_published(directory=tmp_path)
    spo213 = _result_map(report)["SPO-213"]
    assert spo213["passed"] is False
    assert any("XXX" in failure and "unknown" in failure for failure in spo213["failures"])


def test_empty_opponent_fails_spo213(tmp_path: Path) -> None:
    write_clean_tree(tmp_path)
    path = _home_log_path(tmp_path)
    document = json.loads(path.read_text(encoding="utf-8"))
    document["players"][0]["games"][0]["opponent"] = ""
    _write_json(path, document)
    report = check_published(directory=tmp_path)
    spo213 = _result_map(report)["SPO-213"]
    assert spo213["passed"] is False
    assert any("invalid opponent" in failure for failure in spo213["failures"])


def test_non_boolean_home_fails_spo213(tmp_path: Path) -> None:
    write_clean_tree(tmp_path)
    path = _home_log_path(tmp_path)
    document = json.loads(path.read_text(encoding="utf-8"))
    document["players"][0]["games"][0]["home"] = "yes"
    _write_json(path, document)
    report = check_published(directory=tmp_path)
    spo213 = _result_map(report)["SPO-213"]
    assert spo213["passed"] is False
    assert any("home must be a boolean" in failure for failure in spo213["failures"])


def test_slate_gamelog_l10_mismatch_fails_spo213(tmp_path: Path) -> None:
    write_clean_tree(tmp_path)
    path = _home_log_path(tmp_path)
    document = json.loads(path.read_text(encoding="utf-8"))
    document["players"][0]["games"] = document["players"][0]["games"][:4]
    _write_json(path, document)
    report = check_published(directory=tmp_path)
    spo213 = _result_map(report)["SPO-213"]
    assert spo213["passed"] is False
    joined = " ".join(spo213["failures"])
    assert "l10_n" in joined or "l10_hits" in joined


def test_traded_player_l10_still_must_match_slate(tmp_path: Path) -> None:
    """Allowing opponent == current club must not skip L10 consistency."""
    games = _write_traded_player_tree(tmp_path)
    public = _public(tmp_path)
    slate = json.loads((public / "latest" / "slate.json").read_text(encoding="utf-8"))
    for prop in slate["props"]:
        if prop["player"] == TRADED_PLAYER:
            prop["l10_n"] = 1
            prop["l10_hits"] = 0
            prop["l10_pushes"] = 0
    _write_json(public / "latest" / "slate.json", slate)
    report = check_published(directory=tmp_path)
    spo213 = _result_map(report)["SPO-213"]
    assert spo213["passed"] is False
    joined = " ".join(spo213["failures"])
    assert TRADED_PLAYER in joined
    assert "l10_n" in joined or "l10_hits" in joined
    assert games[0]["opponent"] == HOME


def test_clean_tree_still_uses_known_opponents(tmp_path: Path) -> None:
    write_clean_tree(tmp_path)
    path = _home_log_path(tmp_path)
    document = json.loads(path.read_text(encoding="utf-8"))
    for game in document["players"][0]["games"]:
        assert game["opponent"] in NBA_TEAM_SET
        assert isinstance(game["home"], bool)
        assert game["opponent"] != HOME
    report = check_published(directory=tmp_path)
    assert _result_map(report)["SPO-213"]["passed"] is True
