"""A model switch during a game keeps the four snapshot points on one version."""

from __future__ import annotations

from datetime import timedelta

from models import register_model
from snapshot_db import admin_url, conn, migrated_database, model_bundles
from test_snapshot_predictions import (
    SNAPSHOT_POINTS,
    TIP,
    _as_of,
    _register_all,
    _rows,
    _slate,
    _write,
)

_FIXTURES = (admin_url, conn, migrated_database, model_bundles)


def test_switch_during_a_game_keeps_one_model_version(conn: object, model_bundles: object) -> None:
    from models import switch_live_model

    _slate(conn)
    _register_all(conn, model_bundles)
    _write(conn, model_bundles, "12h", _as_of(TIP, "12h") + timedelta(minutes=10))
    uri, feature_hash = model_bundles.versions["pts"]["v2"]
    register_model(
        conn,
        version="pts-v2",
        market="pts",
        family="lightgbm",
        trained_through=TIP.date(),
        code_sha="spo197",
        feature_hash=feature_hash,
        metrics={"holdout_mae": 0.5},
        s3_uri=uri,
        status="candidate",
    )
    switch_live_model(conn, "pts-v2", approved=True, store=model_bundles.store)
    for point in ("6h", "3h", "1h"):
        _write(conn, model_bundles, point, _as_of(TIP, point) + timedelta(minutes=10))
    rows = _rows(conn)
    assert {row["snapshot_point"] for row in rows if row["market"] == "pts"} == set(SNAPSHOT_POINTS)
    assert {row["model_version"] for row in rows if row["market"] == "pts"} == {"pts-v1"}
    live = [
        row
        for row in conn.execute(  # type: ignore[attr-defined]
            "SELECT version, status FROM model_versions WHERE market = 'pts'"
        ).fetchall()
        if row["status"] == "live"
    ]
    assert [row["version"] for row in live] == ["pts-v2"]
