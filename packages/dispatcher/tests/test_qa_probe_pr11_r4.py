"""QA probes for a stale writer that finds the claim already finished."""

from __future__ import annotations

import json
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import UTC, datetime, timedelta
from typing import Any

from dispatcher.claims import claim_key
from dispatcher.plan import DuePoint
from dispatcher.snapshot_task import SnapshotJob, run_claimed_snapshots
from schedule_fixture import FakeS3, PreconditionFailed

NOW = datetime(2026, 3, 8, 4, 30, tzinfo=UTC)
TIP = datetime(2026, 3, 8, 10, 30, tzinfo=UTC)
BUCKET = "synthetic-raw"


def test_lost_completed_race_does_not_commit() -> None:
    """A 412 on the completed put leaves the other writer's rows in place."""
    s3 = _AlreadyCompleted()
    key = _seed(s3, "claimed", NOW)
    conn = _Conn()
    outcomes = run_claimed_snapshots(conn, _Props(), (_job(),), now=NOW, s3=s3, bucket=BUCKET)
    assert outcomes[0].status == "completed"
    assert outcomes[0].observations == 0
    assert conn.committed is False
    assert s3.stored(key)["status"] == "completed"


def test_completed_seen_during_the_write_does_not_commit() -> None:
    """Rows are not replaced when the claim is completed during SQL."""
    s3 = FakeS3()
    key = _seed(s3, "claimed", NOW)

    def finish(_sql: str) -> None:
        _store(s3, key, "completed", NOW)

    conn = _Conn(on_execute=finish)
    outcomes = run_claimed_snapshots(conn, _Props(), (_job(),), now=NOW, s3=s3, bucket=BUCKET)
    assert outcomes[0].status == "completed"
    assert outcomes[0].observations == 0
    assert conn.committed is False
    assert s3.stored(key)["status"] == "completed"


def test_known_missed_stays_missed_when_the_reread_fails() -> None:
    """A claim already read as missed stays missed when the next read fails."""
    s3 = _FailReadsAfter(allow=3)
    key = _seed(s3, "claimed", NOW)

    def miss(_sql: str) -> None:
        _store(s3, key, "missed", NOW)

    conn = _Conn(on_execute=miss)
    outcomes = run_claimed_snapshots(conn, _Props(), (_job(),), now=NOW, s3=s3, bucket=BUCKET)
    assert outcomes[0].status == "missed"
    assert outcomes[0].observations == 0
    assert conn.committed is False
    assert s3.stored(key)["status"] == "missed"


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
    """Returns an empty live board."""

    def player_props(self, game_id: int) -> dict[str, list[object]]:
        return {"data": []}


class _AlreadyCompleted:
    """On a completed put, store the other writer's completed object and raise 412."""

    def __init__(self) -> None:
        self._inner = FakeS3()
        self.objects = self._inner.objects

    def stored(self, key: str) -> dict[str, Any]:
        return self._inner.stored(key)

    def get_object(self, **kwargs: Any) -> dict[str, Any]:
        return self._inner.get_object(**kwargs)

    def put_object(self, **kwargs: Any) -> dict[str, str]:
        body = kwargs["Body"]
        if isinstance(body, str):
            body = body.encode("utf-8")
        document = json.loads(body)
        if document.get("status") == "completed":
            document["vendor_note"] = "other-writer"
            self._inner.objects[kwargs["Key"]] = (
                json.dumps(document, sort_keys=True).encode("utf-8"),
                '"completed-racer"',
            )
            raise PreconditionFailed()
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
