"""Daily morning job: schedule, yesterday's boxes, settle, and public JSON."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from ingest.bdl_client import BdlError

ET = ZoneInfo("America/New_York")
NOW = datetime(2026, 1, 16, 13, 0, tzinfo=UTC)


class _Cursor:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def fetchall(self) -> list[dict[str, Any]]:
        return list(self._rows)

    def fetchone(self) -> dict[str, Any] | None:
        return self._rows[0] if self._rows else None


class FakeConn:
    """Minimal connection that answers the daily job's registry and settlement reads."""

    def __init__(
        self,
        *,
        live_models: int = 1,
        predictions: list[dict[str, Any]] | None = None,
        fail: bool = False,
    ) -> None:
        self.live_models = live_models
        self.predictions = predictions if predictions is not None else []
        self.fail = fail
        self.closed = False
        self.commits = 0

    def execute(self, sql: str, params: object = None) -> _Cursor:
        if self.fail:
            raise RuntimeError("database unavailable")
        text = " ".join(sql.split()).lower()
        if "from model_versions" in text:
            rows = [{"version": f"live-{index}"} for index in range(self.live_models)]
            return _Cursor(rows)
        if "from prediction_snapshots" in text:
            return _Cursor(self.predictions)
        return _Cursor([])

    def commit(self) -> None:
        self.commits += 1

    def rollback(self) -> None:
        return None

    def close(self) -> None:
        self.closed = True

    def transaction(self) -> Any:
        from contextlib import nullcontext

        return nullcontext()


class FakeClient:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.closed = False

    def close(self) -> None:
        self.closed = True


class FakeS3:
    def __init__(self) -> None:
        self.puts: list[dict[str, Any]] = []

    def put_object(self, **kwargs: Any) -> None:
        self.puts.append(kwargs)


def _env(**overrides: str) -> dict[str, str]:
    env = {
        "DATABASE_URL": "postgresql://sports@localhost/sports_lab",
        "BDL_API_KEY": "test-key",
        "SCHEDULE_BUCKET": "raw-bucket",
        "PUBLIC_DATA_BUCKET": "public-bucket",
        "MODELS_BUCKET": "models-bucket",
    }
    env.update(overrides)
    return env


def test_happy_path_runs_all_four_stages(capsys: object) -> None:
    """Schedule, yesterday boxes, settlement, and public publish run in order."""
    from dispatcher.daily_job import run_from_environment

    calls: list[str] = []

    def sync_schedule(conn: Any, client: Any, **kwargs: Any) -> int:
        calls.append("schedule")
        return 4

    def ingest_boxes(conn: Any, client: Any, **kwargs: Any) -> dict[str, int]:
        calls.append("boxes")
        return {"inserted": 10, "updated": 1, "unchanged": 0, "quarantined": 0, "rejected": 0}

    def settle(conn: Any, **kwargs: Any) -> int:
        calls.append("settle")
        return 6

    def publish(conn: Any, **kwargs: Any) -> int:
        calls.append("publish")
        return 12

    conn = FakeConn(live_models=1, predictions=[{"game_id": 1}])
    code = run_from_environment(
        _env(),
        conn=conn,
        client=FakeClient(),
        s3=FakeS3(),
        now=NOW,
        sync_schedule=sync_schedule,
        ingest_boxes=ingest_boxes,
        settle=settle,
        publish=publish,
    )
    assert code == 0
    assert calls == ["schedule", "boxes", "settle", "publish"]
    captured = capsys.readouterr()  # type: ignore[attr-defined]
    text = captured.out + captured.err
    assert "schedule" in text.lower()
    assert "box" in text.lower()
    assert "settle" in text.lower() or "regrade" in text.lower()
    assert "publish" in text.lower()


def test_missing_public_data_bucket_skips_publish_and_exits_zero() -> None:
    """Schedule and stats still succeed when PUBLIC_DATA_BUCKET is unset."""
    from dispatcher.daily_job import run_from_environment

    calls: list[str] = []

    def sync_schedule(conn: Any, client: Any, **kwargs: Any) -> int:
        calls.append("schedule")
        return 1

    def ingest_boxes(conn: Any, client: Any, **kwargs: Any) -> dict[str, int]:
        calls.append("boxes")
        return {"inserted": 0, "updated": 0, "unchanged": 0, "quarantined": 0, "rejected": 0}

    def settle(conn: Any, **kwargs: Any) -> int:
        calls.append("settle")
        return 0

    def publish(conn: Any, **kwargs: Any) -> int:
        calls.append("publish")
        return 1

    env = _env()
    env.pop("PUBLIC_DATA_BUCKET")
    code = run_from_environment(
        env,
        conn=FakeConn(),
        client=FakeClient(),
        s3=FakeS3(),
        now=NOW,
        sync_schedule=sync_schedule,
        ingest_boxes=ingest_boxes,
        settle=settle,
        publish=publish,
    )
    assert code == 0
    assert calls == ["schedule", "boxes", "settle"]


def test_no_live_model_skips_publish_and_exits_zero() -> None:
    """Publish is a no-op when RDS has no live model version."""
    from dispatcher.daily_job import run_from_environment

    calls: list[str] = []

    def sync_schedule(conn: Any, client: Any, **kwargs: Any) -> int:
        calls.append("schedule")
        return 1

    def ingest_boxes(conn: Any, client: Any, **kwargs: Any) -> dict[str, int]:
        calls.append("boxes")
        return {"inserted": 0, "updated": 0, "unchanged": 0, "quarantined": 0, "rejected": 0}

    def settle(conn: Any, **kwargs: Any) -> int:
        calls.append("settle")
        return 0

    def publish(conn: Any, **kwargs: Any) -> int:
        calls.append("publish")
        raise AssertionError("publish must not run without a live model")

    code = run_from_environment(
        _env(),
        conn=FakeConn(live_models=0),
        client=FakeClient(),
        s3=FakeS3(),
        now=NOW,
        sync_schedule=sync_schedule,
        ingest_boxes=ingest_boxes,
        settle=settle,
        publish=publish,
    )
    assert code == 0
    assert calls == ["schedule", "boxes", "settle"]


def test_zero_ungraded_predictions_is_a_safe_noop() -> None:
    """Settlement logs a no-op and the job still exits 0."""
    from dispatcher.daily_job import run_from_environment, settle_yesterday_predictions

    conn = FakeConn(predictions=[])
    graded = settle_yesterday_predictions(conn, now=NOW)
    assert graded == 0

    calls: list[str] = []

    def sync_schedule(conn: Any, client: Any, **kwargs: Any) -> int:
        calls.append("schedule")
        return 0

    def ingest_boxes(conn: Any, client: Any, **kwargs: Any) -> dict[str, int]:
        calls.append("boxes")
        return {"inserted": 0, "updated": 0, "unchanged": 0, "quarantined": 0, "rejected": 0}

    def settle(conn: Any, **kwargs: Any) -> int:
        calls.append("settle")
        return settle_yesterday_predictions(conn, now=kwargs["now"])

    def publish(conn: Any, **kwargs: Any) -> int:
        calls.append("publish")
        return 0

    code = run_from_environment(
        _env(),
        conn=conn,
        client=FakeClient(),
        s3=FakeS3(),
        now=NOW,
        sync_schedule=sync_schedule,
        ingest_boxes=ingest_boxes,
        settle=settle,
        publish=publish,
    )
    assert code == 0
    assert "settle" in calls


def test_database_failure_returns_nonzero() -> None:
    """A database error fails the job so the ECS failure alert can fire."""
    from dispatcher.daily_job import run_from_environment

    def boom(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("database unavailable")

    code = run_from_environment(
        _env(),
        conn=FakeConn(fail=True),
        client=FakeClient(),
        s3=FakeS3(),
        now=NOW,
        sync_schedule=boom,
        ingest_boxes=boom,
        settle=boom,
        publish=boom,
    )
    assert code != 0


def test_api_failure_returns_nonzero() -> None:
    """A BallDontLie error fails the job with a non-zero exit."""
    from dispatcher.daily_job import run_from_environment

    def boom(*args: Any, **kwargs: Any) -> Any:
        raise BdlError("balldontlie unavailable")

    code = run_from_environment(
        _env(),
        conn=FakeConn(),
        client=FakeClient(fail=True),
        s3=FakeS3(),
        now=NOW,
        sync_schedule=boom,
        ingest_boxes=boom,
        settle=boom,
        publish=boom,
    )
    assert code != 0


def test_yesterday_is_the_eastern_calendar_date() -> None:
    """The morning job grades and fetches boxes for yesterday in America/New_York."""
    from dispatcher.daily_job import yesterday_et

    # 13:00 UTC on 16 Jan 2026 is 08:00 EST, so yesterday ET is 15 Jan 2026.
    assert yesterday_et(NOW).isoformat() == "2026-01-15"
    late = datetime(2026, 1, 16, 3, 0, tzinfo=UTC)  # 15 Jan 22:00 EST
    assert yesterday_et(late).isoformat() == "2026-01-14"
