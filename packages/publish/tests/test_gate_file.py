"""The public gate file comes from the newest ``market_gate`` decisions."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from db.constants import MARKETS, SNAPSHOT_POINTS
from publish.publish import publish_predictions
from publish.schema import PublishSchemaError, validate_gate
from publish_db import admin_url, conn, migrated_database
from publish_seed import NOW, insert_gate_row, seed_active_slate, seed_gate

# Imported fixtures stay in this module so pytest registers them here.
_FIXTURES = (admin_url, conn, migrated_database)

EXAM = datetime(2025, 12, 21, 18, 0, tzinfo=UTC)
LATER = datetime(2026, 1, 5, 18, 0, tzinfo=UTC)
ALL_CELLS = [(market, point) for market in MARKETS for point in SNAPSHOT_POINTS]


def _gate_path(root: Path) -> Path:
    return root / "data" / "v1" / "public" / "gate.json"


def _cells(document: dict) -> dict[tuple[str, str], dict]:
    return {(cell["market"], cell["snapshot_point"]): cell for cell in document["cells"]}


def test_gate_file_lists_every_stored_decision(conn: object, tmp_path: Path) -> None:
    seed_active_slate(conn)
    seed_gate(conn, decided_at=EXAM, passed={("pts", "12h"), ("reb", "1h")})
    publish_predictions(conn, tmp_path, now=NOW, version="v1")
    document = json.loads(_gate_path(tmp_path).read_text(encoding="utf-8"))
    assert document["sample"] is False
    assert document["as_of"] == EXAM.isoformat()
    cells = _cells(document)
    assert list(cells) == ALL_CELLS
    assert {key for key, cell in cells.items() if cell["passed"]} == {("pts", "12h"), ("reb", "1h")}
    assert cells[("pts", "12h")] == {
        "market": "pts",
        "snapshot_point": "12h",
        "passed": True,
        "n": 120,
        "hit_rate": 0.55,
    }


def test_the_newest_decision_wins_for_each_cell(conn: object, tmp_path: Path) -> None:
    seed_active_slate(conn)
    seed_gate(conn, decided_at=EXAM, passed=set())
    insert_gate_row(conn, market="ast", point="3h", decided_at=LATER, passed=True)
    publish_predictions(conn, tmp_path, now=NOW, version="v1")
    document = json.loads(_gate_path(tmp_path).read_text(encoding="utf-8"))
    assert _cells(document)[("ast", "3h")]["passed"] is True
    assert document["as_of"] == LATER.isoformat()


def test_an_empty_cell_keeps_a_null_hit_rate(conn: object, tmp_path: Path) -> None:
    seed_active_slate(conn)
    seed_gate(conn, decided_at=EXAM, passed=set())
    insert_gate_row(
        conn, market="blk", point="6h", decided_at=LATER, passed=False, n=0, hit_rate=None
    )
    publish_predictions(conn, tmp_path, now=NOW, version="v1")
    document = json.loads(_gate_path(tmp_path).read_text(encoding="utf-8"))
    assert _cells(document)[("blk", "6h")]["hit_rate"] is None


@pytest.mark.parametrize("stored", [0, 39])
def test_no_gate_file_until_all_forty_cells_are_decided(
    conn: object, tmp_path: Path, stored: int
) -> None:
    seed_active_slate(conn)
    for market, point in ALL_CELLS[:stored]:
        insert_gate_row(conn, market=market, point=point, decided_at=EXAM, passed=True)
    publish_predictions(conn, tmp_path, now=NOW, version="v1")
    assert not _gate_path(tmp_path).exists()
    assert (tmp_path / "data" / "v1" / "public" / "latest" / "slate.json").is_file()


def test_gate_schema_rejects_a_missing_or_repeated_cell() -> None:
    cells = [
        {"market": market, "snapshot_point": point, "passed": False, "n": 0, "hit_rate": None}
        for market, point in ALL_CELLS
    ]
    document = {"sample": False, "as_of": EXAM.isoformat(), "cells": cells}
    validate_gate(document)
    with pytest.raises(PublishSchemaError):
        validate_gate({**document, "cells": cells[:-1]})
    with pytest.raises(PublishSchemaError, match="exactly once"):
        repeated = [
            cell for cell in cells if (cell["market"], cell["snapshot_point"]) != ("blk", "1h")
        ]
        validate_gate({**document, "cells": [*repeated, cells[0]]})
