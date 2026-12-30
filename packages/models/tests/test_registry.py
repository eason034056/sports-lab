"""Postgres model_versions registry."""

from __future__ import annotations

import threading
import time
from datetime import date
from pathlib import Path

import psycopg
import pytest
from models import (
    add_metrics,
    get_model_version,
    list_model_versions,
    load_registered_model,
    promote_model_version,
    register_model,
    retire_model_version,
    save_model,
)
from models.artifacts import LocalArtifactStore
from psycopg.rows import dict_row
from rows import signal_rows
from test_artifacts import _fit


def _register(conn, version: str, *, market: str = "pts", status: str = "candidate", **extra):
    payload = {
        "version": version,
        "market": market,
        "family": "lightgbm",
        "trained_through": date(2024, 6, 1),
        "code_sha": "abc123",
        "feature_hash": "f" * 64,
        "metrics": {"mae": 1.25, "n": 4, "beat_naive_mae": True},
        "s3_uri": f"file:///tmp/{version}",
        "status": status,
    }
    payload.update(extra)
    if payload.get("status") == "live":
        payload.setdefault("approved", True)
    return register_model(conn, **payload)


def test_register_get_and_list_round_trip(conn: object) -> None:
    first = _register(conn, "v1", market="pts")
    _register(conn, "v2", market="reb", status="candidate")
    assert first["version"] == "v1"
    assert first["status"] == "candidate"
    assert first["metrics"] == {"mae": 1.25, "n": 4, "beat_naive_mae": True}
    assert first["trained_through"] == date(2024, 6, 1)
    fetched = get_model_version(conn, "v1")
    assert fetched is not None
    assert fetched["market"] == "pts"
    assert fetched["family"] == "lightgbm"
    assert get_model_version(conn, "missing") is None
    listed = list_model_versions(conn, market="pts")
    assert [row["version"] for row in listed] == ["v1"]
    assert {row["market"] for row in list_model_versions(conn)} == {"pts", "reb"}
    with pytest.raises(ValueError, match="already"):
        _register(conn, "v1")


def test_added_metrics_keep_the_ones_already_there(conn: object) -> None:
    _register(conn, "v1", metrics={"mae": 1.25, "n": 4})
    _register(conn, "v2", metrics={"mae": 9.0})

    add_metrics(conn, "v1", {"n": 5, "note": {"why": "rescored", "by": None}})

    assert get_model_version(conn, "v1")["metrics"] == {
        "mae": 1.25,
        "n": 5,
        "note": {"why": "rescored", "by": None},
    }
    assert get_model_version(conn, "v2")["metrics"] == {"mae": 9.0}
    with pytest.raises(ValueError, match="unknown model version missing"):
        add_metrics(conn, "missing", {"n": 1})


def test_promote_leaves_one_live_version_per_market(conn: object) -> None:
    _register(conn, "pts-a", market="pts")
    _register(conn, "pts-b", market="pts")
    _register(conn, "reb-a", market="reb")
    promote_model_version(conn, "pts-a", approved=True)
    promote_model_version(conn, "reb-a", approved=True)
    promote_model_version(conn, "pts-b", approved=True)
    rows = list_model_versions(conn)
    live = {(row["market"], row["version"]) for row in rows if row["status"] == "live"}
    assert live == {("pts", "pts-b"), ("reb", "reb-a")}
    retired = get_model_version(conn, "pts-a")
    assert retired is not None
    assert retired["status"] == "retired"
    retire_model_version(conn, "pts-b")
    assert get_model_version(conn, "pts-b")["status"] == "retired"
    assert list_model_versions(conn, market="pts", status="live") == []
    with pytest.raises(ValueError, match="unknown"):
        promote_model_version(conn, "missing", approved=True)


def test_register_live_leaves_one_live_row_per_market(conn: object) -> None:
    _register(conn, "live-a", market="pts", status="live")
    _register(conn, "live-b", market="pts", status="live")
    _register(conn, "live-reb", market="reb", status="live")
    live = {(row["market"], row["version"]) for row in list_model_versions(conn, status="live")}
    assert live == {("pts", "live-b"), ("reb", "live-reb")}
    retired = get_model_version(conn, "live-a")
    assert retired is not None
    assert retired["status"] == "retired"


def _advisory_waiters(conn) -> int:
    row = conn.execute(
        """
        SELECT count(*) AS n
        FROM pg_locks
        WHERE locktype = 'advisory' AND NOT granted AND objsubid = 1
        """
    ).fetchone()
    return int(row["n"])


def test_concurrent_promotions_leave_one_live_row(migrated_database: str) -> None:
    versions = ("race-a", "race-b")
    barrier = threading.Barrier(2)
    errors: list[BaseException] = []

    def promote(version: str) -> None:
        try:
            with psycopg.connect(migrated_database, row_factory=dict_row) as connection:
                barrier.wait(timeout=10)
                promote_model_version(connection, version, approved=True)
        except Exception as exc:
            errors.append(exc)

    holder = psycopg.connect(migrated_database, autocommit=True, row_factory=dict_row)
    try:
        with psycopg.connect(migrated_database, row_factory=dict_row) as connection:
            for version in versions:
                _register(connection, version, market="pts")
        holder.execute(
            "SELECT pg_advisory_lock(hashtextextended('model_versions:' || %(market)s, 0))",
            {"market": "pts"},
        )
        threads = [threading.Thread(target=promote, args=(version,)) for version in versions]
        for thread in threads:
            thread.start()
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and _advisory_waiters(holder) < 2:
            time.sleep(0.05)
        holder.execute(
            "SELECT pg_advisory_unlock(hashtextextended('model_versions:' || %(market)s, 0))",
            {"market": "pts"},
        )
        for thread in threads:
            thread.join(timeout=20)
        assert all(not thread.is_alive() for thread in threads)
        assert errors == []
        with psycopg.connect(migrated_database, row_factory=dict_row) as connection:
            rows = [
                row
                for row in list_model_versions(connection, market="pts")
                if row["version"] in versions
            ]
        assert sorted(row["status"] for row in rows) == ["live", "retired"]
    finally:
        holder.close()
        with psycopg.connect(migrated_database, autocommit=True) as connection:
            connection.execute(
                "DELETE FROM model_versions WHERE version = ANY(%s)",
                (list(versions),),
            )


def test_failed_promotion_does_not_retire_the_live_row(conn: object) -> None:
    _register(conn, "pts-live", market="pts")
    _register(conn, "v-block", market="pts")
    promote_model_version(conn, "pts-live", approved=True)
    conn.execute(  # type: ignore[attr-defined]
        """
        CREATE FUNCTION reject_named_live() RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
            IF NEW.version = 'v-block' AND NEW.status = 'live' THEN
                RAISE EXCEPTION 'blocked promotion';
            END IF;
            RETURN NEW;
        END;
        $$
        """
    )
    conn.execute(  # type: ignore[attr-defined]
        """
        CREATE TRIGGER model_versions_reject_named_live
        BEFORE UPDATE ON model_versions
        FOR EACH ROW
        EXECUTE FUNCTION reject_named_live()
        """
    )
    with pytest.raises(psycopg.Error):
        promote_model_version(conn, "v-block", approved=True)
    assert get_model_version(conn, "pts-live")["status"] == "live"
    assert get_model_version(conn, "v-block")["status"] == "candidate"
    assert len(list_model_versions(conn, market="pts", status="live")) == 1


def test_registry_rejects_non_finite_metrics_and_unknown_labels(conn: object) -> None:
    with pytest.raises(ValueError, match="finite"):
        _register(conn, "nan", metrics={"mae": float("nan")})
    with pytest.raises(ValueError, match="finite"):
        _register(conn, "inf", metrics={"rmse": float("inf")})
    with pytest.raises(ValueError, match="market"):
        _register(conn, "bad-market", market="points")
    with pytest.raises(ValueError, match="family"):
        _register(conn, "bad-family", family="baseline")
    with pytest.raises(ValueError, match="status"):
        _register(conn, "bad-status", status="champion")
    assert list_model_versions(conn) == []


def test_load_registered_model_restores_predictions(conn: object, tmp_path: Path) -> None:
    store = LocalArtifactStore(tmp_path)
    rows = signal_rows()
    from models import VariantSpec

    variant = VariantSpec("pooled", "mean", "direct", False)
    model = _fit(rows, family="lightgbm", variant=variant, market="pts")
    uri = save_model(model, store, "registered")
    register_model(
        conn,
        version=model.version,
        market=model.market,
        family=model.family,
        trained_through=model.trained_through,
        code_sha=model.code_sha,
        feature_hash=model.feature_hash,
        metrics={"mae": 1.0},
        s3_uri=uri,
        status="candidate",
    )
    loaded = load_registered_model(conn, model.version, store)
    left = model.predict(rows)
    right = loaded.predict(rows)
    for original, restored in zip(left, right, strict=True):
        assert abs(original - restored) <= 1e-6
