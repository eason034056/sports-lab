"""QA probes for rollback, stale running claims, and unread terminal status."""

from __future__ import annotations

import json
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import UTC, datetime, timedelta
from typing import Any

from dispatcher.claims import claim_for_run, claim_key, record_missed
from dispatcher.plan import DuePoint
from dispatcher.snapshot_task import SnapshotJob, run_claimed_snapshots
from ingest.bdl_client import BdlApiError
from schedule_fixture import FakeS3

NOW = datetime(2026, 3, 8, 4, 30, tzinfo=UTC)
TIP = datetime(2026, 3, 8, 10, 30, tzinfo=UTC)
BUCKET = "synthetic-raw"


def test_missed_during_the_write_does_not_commit() -> None:
    """A claim flipped to missed during SQL rolls the transaction back."""
    s3 = FakeS3()
    key = _seed(s3, "claimed", NOW)

    def flip(_sql: str) -> None:
        _store(s3, key, "missed", NOW)

    conn = _Conn(on_execute=flip)
    outcomes = run_claimed_snapshots(conn, _Props(), (_job(),), now=NOW, s3=s3, bucket=BUCKET)
    assert outcomes[0].status == "missed"
    assert outcomes[0].observations == 0
    assert conn.committed is False
    assert s3.stored(key)["status"] == "missed"


def test_record_missed_during_the_write_does_not_commit_when_running_was_not_set() -> None:
    """A failed running put leaves a stale claimed object, which missed can still take."""
    s3 = _RaiseOnStatus("running")
    key = _seed(s3, "claimed", NOW - timedelta(minutes=30))

    def miss(_sql: str) -> None:
        record_missed(s3, BUCKET, _point(), NOW)

    conn = _Conn(on_execute=miss)
    outcomes = run_claimed_snapshots(conn, _Props(), (_job(),), now=NOW, s3=s3, bucket=BUCKET)
    assert outcomes[0].status == "missed"
    assert conn.committed is False
    assert s3.stored(key)["status"] == "missed"


def test_failed_status_error_leaves_a_retryable_claim() -> None:
    """A put of failed that raises does not stick the point on running."""
    s3 = _RaiseOnStatus("failed")
    key = _seed(s3, "claimed", NOW)
    conn = _Conn()
    outcomes = run_claimed_snapshots(
        conn,
        _Props(error=BdlApiError(500, "upstream")),
        (_job(),),
        now=NOW,
        s3=s3,
        bucket=BUCKET,
    )
    assert outcomes[0].status == "failed"
    assert _retryable(s3)
    assert s3.stored(key)["status"] != "running"


def test_unexpected_fetch_error_does_not_stick_running() -> None:
    """A non-BdlError from the fetch leaves running before it propagates."""
    s3 = FakeS3()
    key = _seed(s3, "claimed", NOW)
    conn = _Conn()
    try:
        run_claimed_snapshots(
            conn,
            _Props(error=RuntimeError("parser blew up")),
            (_job(),),
            now=NOW,
            s3=s3,
            bucket=BUCKET,
        )
    except RuntimeError as exc:
        assert str(exc) == "parser blew up"
    else:
        raise AssertionError("unexpected fetch error was swallowed")
    assert s3.stored(key)["status"] != "running"
    assert _retryable(s3)


def test_completed_claim_fetch_error_does_not_downgrade_the_run() -> None:
    """An already completed claim is not fetched and is not stored as failed."""
    s3 = FakeS3()
    key = _seed(s3, "completed", NOW)
    conn = _Conn()
    run_claimed_snapshots(
        conn,
        _Props(error=BdlApiError(500, "upstream")),
        (_job(),),
        now=NOW,
        s3=s3,
        bucket=BUCKET,
    )
    assert s3.stored(key)["status"] == "completed"
    assert conn.committed is False


def test_status_read_error_does_not_store_a_missed_claim() -> None:
    """The first read that sees missed is enough. A later read error does not commit."""
    s3 = _FailReadsAfter(allow=1)
    key = _seed(s3, "missed", NOW)
    conn = _Conn()
    outcomes = run_claimed_snapshots(conn, _Props(), (_job(),), now=NOW, s3=s3, bucket=BUCKET)
    assert s3.stored(key)["status"] == "missed"
    assert conn.committed is False
    assert outcomes[0].status == "missed"


def _point() -> DuePoint:
    return DuePoint(
        game_id=7001,
        tip_utc=TIP,
        point="12h",
        target_at=TIP - timedelta(hours=12),
    )


def _job() -> SnapshotJob:
    point = _point()
    return SnapshotJob(
        game_id=point.game_id,
        tip_utc=point.tip_utc,
        point=point.point,
        claim_key=claim_key(point.game_id, point.tip_utc, point.point),
        target_at=point.target_at,
    )


def _retryable(s3: Any) -> bool:
    """True when a tick 30 minutes later can claim or miss the point."""
    later = NOW + timedelta(minutes=30)
    point = _point()
    if claim_for_run(s3, BUCKET, point, later) is not None:
        return True
    return record_missed(s3, BUCKET, point, later)


def _seed(s3: Any, status: str, claimed_at: datetime) -> str:
    key = claim_key(7001, TIP, "12h")
    _store(s3, key, status, claimed_at)
    return key


def _store(s3: Any, key: str, status: str, claimed_at: datetime) -> None:
    body = json.dumps(
        {
            "claimed_at": claimed_at.isoformat(),
            "game_id": 7001,
            "point": "12h",
            "status": status,
            "tip_utc": TIP.isoformat(),
        },
        sort_keys=True,
    ).encode()
    s3.objects[key] = (body, f'"{status}"')


class _Cursor:
    def fetchall(self) -> list[object]:
        return []

    def fetchone(self) -> dict[str, int]:
        return {"n": 0}


class _Conn:
    """Records whether the open transaction committed."""

    def __init__(self, on_execute: Callable[[str], None] | None = None) -> None:
        self.on_execute = on_execute
        self.committed = False

    def execute(self, sql: str, params: object = None) -> _Cursor:
        if self.on_execute is not None:
            self.on_execute(sql)
        return _Cursor()

    def transaction(self) -> AbstractContextManager[None]:
        return _Transaction(self)


class _Transaction:
    def __init__(self, conn: _Conn) -> None:
        self.conn = conn

    def __enter__(self) -> None:
        return None

    def __exit__(self, exc_type: object, exc: object, tb: object) -> bool:
        self.conn.committed = exc_type is None
        return False


class _Props:
    """Returns an empty board, or raises the error it was built with."""

    def __init__(self, error: BaseException | None = None) -> None:
        self.error = error

    def player_props(self, game_id: int) -> dict[str, list[object]]:
        if self.error is not None:
            raise self.error
        return {"data": []}


class _RaiseOnStatus:
    """S3 double that rejects a put whose document status equals ``blocked``."""

    def __init__(self, blocked: str) -> None:
        self._inner = FakeS3()
        self.blocked = blocked
        self.objects = self._inner.objects

    def stored(self, key: str) -> dict[str, Any]:
        return self._inner.stored(key)

    def get_object(self, **kwargs: Any) -> dict[str, Any]:
        return self._inner.get_object(**kwargs)

    def put_object(self, **kwargs: Any) -> dict[str, str]:
        body = kwargs["Body"]
        if isinstance(body, str):
            body = body.encode("utf-8")
        if json.loads(body).get("status") == self.blocked:
            raise RuntimeError("status put failed")
        return self._inner.put_object(**kwargs)


class _FailReadsAfter:
    """S3 double whose get_object fails after ``allow`` successful reads."""

    def __init__(self, allow: int) -> None:
        self._inner = FakeS3()
        self.allow = allow
        self.reads = 0
        self.objects = self._inner.objects

    def stored(self, key: str) -> dict[str, Any]:
        return self._inner.stored(key)

    def get_object(self, **kwargs: Any) -> dict[str, Any]:
        self.reads += 1
        if self.reads > self.allow:
            raise RuntimeError("claim read failed")
        return self._inner.get_object(**kwargs)

    def put_object(self, **kwargs: Any) -> dict[str, str]:
        return self._inner.put_object(**kwargs)
