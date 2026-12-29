"""SPO-214: published props omit gate_open. The gate file stays market_gate."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from db.constants import MARKETS, SNAPSHOT_POINTS
from publish.publish import publish_predictions
from publish.query import load_active_predictions
from publish_db import admin_url, conn, migrated_database
from publish_seed import DATE_ET, GAME_ID, NOW, seed_active_slate, seed_gate
from test_publish_predictions import _public, _read

_FIXTURES = (admin_url, conn, migrated_database)


def test_active_prediction_query_has_no_gate_open(conn: object) -> None:
    """The publisher reads active rows without a per-prediction gate flag."""
    seed_active_slate(conn)
    rows = load_active_predictions(conn, [date.fromisoformat(DATE_ET)])
    assert rows
    for row in rows:
        assert "gate_open" not in row
        assert row["status"] == "active"


def test_published_props_omit_gate_open_and_keep_every_row(conn: object, tmp_path: Path) -> None:
    """Every stored market and snapshot still publishes. gate.json stays separate."""
    seed_active_slate(conn)
    seed_gate(conn, decided_at=NOW, passed={("pts", "12h")})
    publish_predictions(conn, tmp_path, now=NOW)
    slate = _read(_public(tmp_path, "latest", "slate.json"))
    assert slate["props"]
    assert all("gate_open" not in prop for prop in slate["props"])
    combos = {(prop["market"], prop["snapshot_point"]) for prop in slate["props"]}
    expected = {(market, point) for market in MARKETS for point in SNAPSHOT_POINTS}
    assert combos == expected
    for point in SNAPSHOT_POINTS:
        game = _read(_public(tmp_path, "games", str(GAME_ID), f"{point}.json"))
        assert all("gate_open" not in prop for prop in game["props"])
        assert {prop["market"] for prop in game["props"]} == set(MARKETS)
    gate = _read(_public(tmp_path, "gate.json"))
    assert len(gate["cells"]) == 40
