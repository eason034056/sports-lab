"""Read and write ``model_versions``.

Promoting a version to ``live``, or inserting one already ``live``, retires
any other live version of the same market in the same transaction. The
transaction takes ``pg_advisory_xact_lock(hashtextextended('model_versions:'
|| market, 0))`` first, so two writers cannot both leave a market live.

A version becomes ``live`` only when the caller passes ``approved=True``.
Weekly retrain registers a ``candidate`` and does not promote it.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from datetime import date, datetime

from psycopg.types.json import Jsonb

from models.contract import MODEL_FAMILIES, MODEL_STATUSES, require_family, require_market
from models.model import TrainedModel, load_model


class ApprovalRequiredError(RuntimeError):
    """A model cannot become live until the caller records explicit approval."""

    def __init__(self, version: str | None = None) -> None:
        self.version = version
        if version:
            super().__init__(f"model version {version} cannot go live without explicit approval")
        else:
            super().__init__("a model cannot go live without explicit approval")


_COLUMNS = """
    version, market, family, trained_through, code_sha, feature_hash,
    metrics, s3_uri, status, created_at
"""


def register_model(
    conn,
    *,
    version: str,
    market: str,
    family: str,
    trained_through: date,
    code_sha: str,
    feature_hash: str,
    metrics: Mapping,
    s3_uri: str,
    status: str = "candidate",
    approved: bool = False,
) -> dict:
    """Insert one model version and return the stored row."""
    market = require_market(market)
    family = require_family(family)
    if status not in MODEL_STATUSES:
        raise ValueError(f"status must be one of {', '.join(MODEL_STATUSES)}, not {status}")
    if status == "live":
        _require_approval(approved, version)
    if not version or not code_sha or not feature_hash or not s3_uri:
        raise ValueError("version, code_sha, feature_hash, and s3_uri are required")
    _require_finite_metrics(metrics)
    trained = _as_date(trained_through)
    payload = {
        "version": version,
        "market": market,
        "family": family,
        "trained_through": trained,
        "code_sha": code_sha,
        "feature_hash": feature_hash,
        "metrics": Jsonb(_plain_metrics(metrics)),
        "s3_uri": s3_uri,
        "status": status,
    }
    try:
        if status == "live":
            with conn.transaction():
                _lock_model_market(conn, market)
                _retire_other_live(conn, market, version)
                _insert_model_version(conn, payload)
        else:
            _insert_model_version(conn, payload)
    except Exception as exc:
        if exc.__class__.__name__ == "UniqueViolation":
            raise ValueError(f"model version {version} is already registered") from exc
        raise
    row = get_model_version(conn, version)
    if row is None:
        raise RuntimeError(f"model version {version} was not stored")
    return row


def get_model_version(conn, version: str) -> dict | None:
    """Return one model version, or ``None`` when ``version`` is absent."""
    row = conn.execute(
        f"SELECT {_COLUMNS} FROM model_versions WHERE version = %(version)s",
        {"version": version},
    ).fetchone()
    return None if row is None else _row_dict(row)


def list_model_versions(
    conn, *, market: str | None = None, status: str | None = None
) -> list[dict]:
    """Return model versions, optionally limited to one market or status."""
    if market is not None:
        require_market(market)
    if status is not None and status not in MODEL_STATUSES:
        raise ValueError(f"status must be one of {', '.join(MODEL_STATUSES)}, not {status}")
    rows = conn.execute(
        f"""
        SELECT {_COLUMNS}
        FROM model_versions
        WHERE (%(market)s::text IS NULL OR market = %(market)s)
          AND (%(status)s::text IS NULL OR status = %(status)s)
        ORDER BY market, version
        """,
        {"market": market, "status": status},
    ).fetchall()
    return [_row_dict(row) for row in rows]


def promote_model_version(conn, version: str, *, approved: bool = False) -> dict:
    """Make ``version`` live and retire the previous live version of its market.

    ``approved`` must be true. Both updates share one transaction. The market
    advisory lock is taken before the retire, so a second promotion of the
    same market waits and then sees the committed live row. If the live
    update fails, the retire is rolled back with it.
    """
    _require_approval(approved, version)
    with conn.transaction():
        found = conn.execute(
            "SELECT market FROM model_versions WHERE version = %(version)s",
            {"version": version},
        ).fetchone()
        if found is None:
            raise ValueError(f"unknown model version {version}")
        _lock_model_market(conn, found["market"])
        current = conn.execute(
            f"""
            SELECT {_COLUMNS}
            FROM model_versions
            WHERE version = %(version)s
            FOR UPDATE
            """,
            {"version": version},
        ).fetchone()
        if current is None:
            raise ValueError(f"unknown model version {version}")
        _retire_other_live(conn, current["market"], version)
        conn.execute(
            """
            UPDATE model_versions
            SET status = 'live'
            WHERE version = %(version)s
            """,
            {"version": version},
        )
    row = get_model_version(conn, version)
    if row is None:
        raise RuntimeError(f"unknown model version {version}")
    return row


def retire_model_version(conn, version: str) -> dict:
    """Set ``version`` to ``retired``."""
    current = get_model_version(conn, version)
    if current is None:
        raise ValueError(f"unknown model version {version}")
    conn.execute(
        "UPDATE model_versions SET status = 'retired' WHERE version = %(version)s",
        {"version": version},
    )
    row = get_model_version(conn, version)
    if row is None:
        raise RuntimeError(f"unknown model version {version}")
    return row


def add_metrics(conn, version: str, extra: Mapping) -> None:
    """Merge ``extra`` into the metrics of ``version``. A key it already has is replaced."""
    updated = conn.execute(
        """
        UPDATE model_versions
        SET metrics = metrics || %(extra)s
        WHERE version = %(version)s
        """,
        {"extra": Jsonb(json_ready(extra)), "version": version},
    )
    if updated.rowcount != 1:
        raise ValueError(f"unknown model version {version}")


def load_registered_model(conn, version: str, store) -> TrainedModel:
    """Load the bundle stored at the version's URI."""
    row = get_model_version(conn, version)
    if row is None:
        raise ValueError(f"unknown model version {version}")
    if row["family"] not in MODEL_FAMILIES:
        raise ValueError(f"family must be one of {', '.join(MODEL_FAMILIES)}, not {row['family']}")
    return load_model(store, row["s3_uri"])


def _lock_model_market(conn, market: str) -> None:
    """Block other writers for this market until the transaction ends."""
    conn.execute(
        """
        SELECT pg_advisory_xact_lock(
            hashtextextended('model_versions:' || %(market)s, 0)
        )
        """,
        {"market": market},
    )


def _retire_other_live(conn, market: str, version: str) -> None:
    conn.execute(
        """
        UPDATE model_versions
        SET status = 'retired'
        WHERE market = %(market)s
          AND status = 'live'
          AND version <> %(version)s
        """,
        {"market": market, "version": version},
    )


def _insert_model_version(conn, payload: Mapping) -> None:
    conn.execute(
        """
        INSERT INTO model_versions (
            version, market, family, trained_through, code_sha, feature_hash,
            metrics, s3_uri, status
        ) VALUES (
            %(version)s, %(market)s, %(family)s, %(trained_through)s, %(code_sha)s,
            %(feature_hash)s, %(metrics)s, %(s3_uri)s, %(status)s
        )
        """,
        payload,
    )


def _require_finite_metrics(metrics: Mapping) -> None:
    if not isinstance(metrics, Mapping):
        raise ValueError("metrics must be a mapping of finite numbers")
    _walk_finite(metrics, "metrics")


def _require_approval(approved: bool, version: str | None = None) -> None:
    if approved is not True:
        raise ApprovalRequiredError(version)


def _walk_finite(value: object, label: str) -> None:
    if isinstance(value, bool):
        return
    if label == "previous_live_version" and isinstance(value, str) and value:
        return
    if isinstance(value, int | float):
        if not math.isfinite(float(value)):
            raise ValueError(f"metric {label} must be finite")
        return
    if isinstance(value, Mapping):
        for key, item in value.items():
            _walk_finite(item, str(key))
        return
    if isinstance(value, list | tuple):
        for item in value:
            _walk_finite(item, label)
        return
    raise ValueError(f"metric {label} must be a finite number")


def _plain_metrics(metrics: Mapping) -> dict:
    return json_ready(metrics)


def json_ready(value: object) -> object:
    """Convert mappings to plain JSON values."""
    if isinstance(value, Mapping):
        return {str(key): json_ready(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [json_ready(item) for item in value]
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return value
    if isinstance(value, int | float):
        return value
    raise ValueError(f"value {value!r} is not JSON data")


def _as_date(value: date) -> date:
    if isinstance(value, datetime):
        return value.date()
    if type(value) is date:
        return value
    raise ValueError("trained_through must be a date")


def _row_dict(row: Mapping) -> dict:
    return {
        "version": row["version"],
        "market": row["market"],
        "family": row["family"],
        "trained_through": row["trained_through"],
        "code_sha": row["code_sha"],
        "feature_hash": row["feature_hash"],
        "metrics": row["metrics"],
        "s3_uri": row["s3_uri"],
        "status": row["status"],
        "created_at": row["created_at"],
    }
