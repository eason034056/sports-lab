"""QA probes for a completed put that loses the race or raises."""

from __future__ import annotations

import json
from contextlib import AbstractContextManager
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from dispatcher.claims import claim_key
from dispatcher.plan import DuePoint
from dispatcher.snapshot_task import SnapshotJob, run_claimed_snapshots
from schedule_fixture import ConditionalRequestConflict, FakeS3, PreconditionFailed

NOW = datetime(2026, 3, 8, 4, 30, tzinfo=UTC)
TIP = datetime(2026, 3, 8, 10, 30, tzinfo=UTC)
BUCKET = "synthetic-raw"


@pytest.mark.parametrize(
    "conflict",
    [PreconditionFailed, ConditionalRequestConflict],
    ids=["412", "409"],
)
def test_missed_race_during_completed_put_rolls_back(conflict: type[Exception]) -> None:
    """A missed writer that wins the completed put rolls the database back."""
    s3 = _FlipToMissed(conflict)
    key = _seed(s3, "claimed", NOW)
    conn = _Conn()
    outcomes = run_claimed_snapshots(conn, _Props(), (_job(),), now=NOW, s3=s3, bucket=BUCKET)
    assert outcomes[0].status == "missed"
    assert outcomes[0].observations == 0
    assert conn.committed is False
    assert s3.stored(key)["status"] == "missed"


def test_completed_put_error_does_not_commit_an_open_claim() -> None:
    """A completed put that raises does not commit while the claim is still open."""
    s3 = _RaiseOnCompleted()
    key = _seed(s3, "claimed", NOW)
    conn = _Conn()
    outcomes = run_claimed_snapshots(conn, _Props(), (_job(),), now=NOW, s3=s3, bucket=BUCKET)
    assert outcomes[0].status != "completed"
    assert conn.committed is False
    assert s3.stored(key)["status"] != "completed"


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
    return key


class _Cursor:
    def fetchall(self) -> list[object]:
        return []

    def fetchone(self) -> dict[str, int]:
        return {"n": 0}


class _Conn:
    """Records whether the open transaction committed."""

    def __init__(self) -> None:
        self.committed = False

    def execute(self, sql: str, params: object = None) -> _Cursor:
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


class _FlipToMissed:
    """On a completed put, store missed and raise the conditional-write error."""

    def __init__(self, conflict: type[Exception]) -> None:
        self._inner = FakeS3()
        self.conflict = conflict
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
            document["status"] = "missed"
            self._inner.objects[kwargs["Key"]] = (
                json.dumps(document, sort_keys=True).encode("utf-8"),
                '"missed-racer"',
            )
            raise self.conflict()
        return self._inner.put_object(**kwargs)


class _RaiseOnCompleted:
    """Rejects a completed put and leaves the stored object unchanged."""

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
        if json.loads(body).get("status") == "completed":
            raise RuntimeError("completed put failed")
        return self._inner.put_object(**kwargs)
