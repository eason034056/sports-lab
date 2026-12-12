"""QA probes for the snapshot task import path and terminal claim writes."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta

from dispatcher.claims import claim_key, record_claim_status
from dispatcher.plan import DuePoint
from dispatcher.snapshot_task import SnapshotJob, run_claimed_snapshots
from schedule_fixture import FakeS3


def test_snapshot_command_reaches_the_batch_check() -> None:
    """The container command should reject an empty batch, not die on import."""
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    env["SNAPSHOT_BATCH"] = ""
    completed = subprocess.run(
        [sys.executable, "-m", "dispatcher.snapshot_task"],
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )
    assert completed.returncode == 2
    assert "SNAPSHOT_BATCH is required" in completed.stderr


def test_completing_a_claim_does_not_resurrect_missed() -> None:
    """A point already marked missed stays missed when a late task writes."""
    tip = datetime(2026, 3, 8, 10, 30, tzinfo=UTC)
    now = tip - timedelta(hours=6)
    point = DuePoint(
        game_id=7001,
        tip_utc=tip,
        point="12h",
        target_at=tip - timedelta(hours=12),
    )
    key = claim_key(7001, tip, "12h")
    s3 = FakeS3()
    body = json.dumps(
        {
            "claimed_at": now.isoformat(),
            "game_id": 7001,
            "point": "12h",
            "status": "missed",
            "tip_utc": tip.isoformat(),
        },
        sort_keys=True,
    ).encode()
    s3.objects[key] = (body, '"missed"')
    record_claim_status(s3, "synthetic-raw", point, "completed", now)
    assert s3.stored(key)["status"] == "missed"


def test_completed_claim_is_not_overwritten() -> None:
    """completed is terminal, same as missed."""
    tip = datetime(2026, 3, 8, 10, 30, tzinfo=UTC)
    now = tip - timedelta(hours=6)
    point = DuePoint(
        game_id=7001,
        tip_utc=tip,
        point="12h",
        target_at=tip - timedelta(hours=12),
    )
    key = claim_key(7001, tip, "12h")
    s3 = FakeS3()
    _seed(s3, key, tip, now, "completed")
    assert record_claim_status(s3, "synthetic-raw", point, "failed", now) is False
    assert s3.puts == []
    assert s3.stored(key)["status"] == "completed"


def test_claimed_point_is_running_before_the_fetch() -> None:
    """The task marks running before it asks for props, then completes the claim."""
    tip = datetime(2026, 3, 8, 10, 30, tzinfo=UTC)
    now = tip - timedelta(hours=6)
    key = claim_key(7001, tip, "12h")
    s3 = FakeS3()
    _seed(s3, key, tip, now, "claimed")
    client = _StatusClient(s3, key)
    conn = _Conn()
    outcomes = run_claimed_snapshots(
        conn,
        client,
        (_job(tip),),
        now=now,
        s3=s3,
        bucket="synthetic-raw",
    )
    assert client.status_at_fetch == "running"
    assert s3.stored(key)["status"] == "completed"
    assert outcomes[0].status == "completed"
    assert conn.statements


def test_missed_claim_skips_fetch_and_database_writes() -> None:
    """A claim that is already missed is not fetched and writes no rows."""
    tip = datetime(2026, 3, 8, 10, 30, tzinfo=UTC)
    now = tip - timedelta(hours=6)
    key = claim_key(7001, tip, "12h")
    s3 = FakeS3()
    _seed(s3, key, tip, now, "missed")
    client = _StatusClient(s3, key)
    conn = _Conn()
    outcomes = run_claimed_snapshots(
        conn,
        client,
        (_job(tip),),
        now=now,
        s3=s3,
        bucket="synthetic-raw",
    )
    assert client.calls == 0
    assert conn.statements == []
    assert s3.stored(key)["status"] == "missed"
    assert outcomes[0].status == "missed"


def test_claim_marked_missed_during_fetch_skips_the_database() -> None:
    """A board that becomes missed while the fetch runs is not stored."""
    tip = datetime(2026, 3, 8, 10, 30, tzinfo=UTC)
    now = tip - timedelta(hours=6)
    key = claim_key(7001, tip, "12h")
    s3 = FakeS3()
    _seed(s3, key, tip, now, "claimed")
    client = _MissAfterFetch(s3, key, tip, now)
    conn = _Conn()
    outcomes = run_claimed_snapshots(
        conn,
        client,
        (_job(tip),),
        now=now,
        s3=s3,
        bucket="synthetic-raw",
    )
    assert client.calls == 1
    assert conn.statements == []
    assert s3.stored(key)["status"] == "missed"
    assert outcomes[0].status == "missed"


def _job(tip: datetime) -> SnapshotJob:
    return SnapshotJob(
        game_id=7001,
        tip_utc=tip,
        point="12h",
        claim_key=claim_key(7001, tip, "12h"),
        target_at=tip - timedelta(hours=12),
    )


def _seed(s3: FakeS3, key: str, tip: datetime, now: datetime, status: str) -> None:
    body = json.dumps(
        {
            "claimed_at": now.isoformat(),
            "game_id": 7001,
            "point": "12h",
            "status": status,
            "tip_utc": tip.isoformat(),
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
    """Records SQL. An empty statement list means the run wrote nothing."""

    def __init__(self) -> None:
        self.statements: list[str] = []

    def execute(self, sql: str, params: object = None) -> _Cursor:
        self.statements.append(sql)
        return _Cursor()

    def transaction(self) -> nullcontext[None]:
        return nullcontext()


class _StatusClient:
    """Records the claim status at the moment props are requested."""

    def __init__(self, s3: FakeS3, key: str) -> None:
        self.s3 = s3
        self.key = key
        self.calls = 0
        self.status_at_fetch: str | None = None

    def player_props(self, game_id: int) -> dict[str, list[object]]:
        self.calls += 1
        self.status_at_fetch = self.s3.stored(self.key)["status"]
        return {"data": []}


class _MissAfterFetch:
    """Marks the claim missed during the fetch, as a slow retry would."""

    def __init__(self, s3: FakeS3, key: str, tip: datetime, now: datetime) -> None:
        self.s3 = s3
        self.key = key
        self.tip = tip
        self.now = now
        self.calls = 0

    def player_props(self, game_id: int) -> dict[str, list[object]]:
        self.calls += 1
        body = json.dumps(
            {
                "claimed_at": self.now.isoformat(),
                "game_id": 7001,
                "point": "12h",
                "status": "missed",
                "tip_utc": self.tip.isoformat(),
            },
            sort_keys=True,
        ).encode()
        self.s3.objects[self.key] = (body, '"late-missed"')
        return {"data": []}
