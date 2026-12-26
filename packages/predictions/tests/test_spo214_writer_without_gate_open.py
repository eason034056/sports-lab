"""SPO-214: the snapshot writer stores predictions without gate_open."""

from __future__ import annotations

import inspect
from datetime import timedelta

from predictions.writer import write_snapshot_predictions
from snapshot_db import admin_url, conn, migrated_database, model_bundles
from test_snapshot_predictions import (
    TIP,
    _as_of,
    _register_all,
    _rows,
    _slate,
    _write,
)

_FIXTURES = (admin_url, conn, migrated_database, model_bundles)


def test_writer_signature_has_no_gate_argument() -> None:
    """Callers score a snapshot without passing a gate map."""
    parameters = inspect.signature(write_snapshot_predictions).parameters
    assert "gate" not in parameters
    assert "store" in parameters
    assert "now" in parameters


def test_written_rows_have_no_gate_open(conn: object, model_bundles: object) -> None:
    """A due snapshot writes finite predictions and does not store gate_open."""
    _slate(conn)
    _register_all(conn, model_bundles)
    now = _as_of(TIP, "12h") + timedelta(minutes=5)
    written = _write(conn, model_bundles, "12h", now)
    assert written
    rows = _rows(conn)
    assert rows
    for row in written:
        assert "gate_open" not in row
        assert row["status"] == "active"
        assert row["prediction"] is not None
    for row in rows:
        assert "gate_open" not in row
        assert row["status"] == "active"
