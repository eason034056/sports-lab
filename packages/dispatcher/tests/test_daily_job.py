"""Daily morning job: schedule, yesterday's boxes, settle, and public JSON."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from botocore.exceptions import ClientError
from gamelog.publish import TEAM_CACHE_CONTROL
from gamelog.teams import NBA_TEAMS
from ingest.bdl_client import BdlError

ET = ZoneInfo("America/New_York")
NOW = datetime(2026, 1, 16, 13, 0, tzinfo=UTC)
LATEST_GAMELOG_CACHE_CONTROL = "public, max-age=60"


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
    """In-memory S3 that can enforce ``IfNoneMatch='*'`` the way PutObject does."""

    def __init__(self, *, fail_on: str | None = None, fail_code: str = "AccessDenied") -> None:
        self.puts: list[dict[str, Any]] = []
        self.objects: dict[str, bytes] = {}
        self.fail_on = fail_on
        self.fail_code = fail_code

    def put_object(self, **kwargs: Any) -> None:
        key = str(kwargs["Key"])
        if self.fail_on is not None and key == self.fail_on:
            raise ClientError(
                {
                    "Error": {"Code": self.fail_code, "Message": "simulated S3 failure"},
                    "ResponseMetadata": {"HTTPStatusCode": 403},
                },
                "PutObject",
            )
        if kwargs.get("IfNoneMatch") == "*" and key in self.objects:
            raise ClientError(
                {
                    "Error": {
                        "Code": "PreconditionFailed",
                        "Message": "At least one of the pre-conditions you specified did not hold",
                    },
                    "ResponseMetadata": {"HTTPStatusCode": 412},
                },
                "PutObject",
            )
        body = kwargs["Body"]
        raw = body if isinstance(body, bytes) else str(body).encode("utf-8")
        self.objects[key] = raw
        self.puts.append(kwargs)

    def get_object(self, **kwargs: Any) -> dict[str, Any]:
        key = str(kwargs["Key"])
        if key not in self.objects:
            raise ClientError(
                {
                    "Error": {"Code": "NoSuchKey", "Message": "missing"},
                    "ResponseMetadata": {"HTTPStatusCode": 404},
                },
                "GetObject",
            )
        return {"Body": _BytesBody(self.objects[key])}


class _BytesBody:
    def __init__(self, raw: bytes) -> None:
        self._raw = raw

    def read(self) -> bytes:
        return self._raw


def _env(**overrides: str) -> dict[str, str]:
    env = {
        "DATABASE_URL": "postgresql://sports@localhost/sports_lab",
        "BDL_API_KEY": "test-key",
        "SCHEDULE_BUCKET": "raw-bucket",
        "PUBLIC_DATA_BUCKET": "public-bucket",
        "MODELS_BUCKET": "models-bucket",
        "SITE_URL": "https://site.test",
    }
    env.update(overrides)
    return env


def test_happy_path_runs_every_stage(capsys: object) -> None:
    """Schedule, yesterday boxes, settlement, publish, and the site check run in order."""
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

    def verify(site_url: str) -> bool:
        calls.append(f"verify {site_url}")
        return True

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
        verify=verify,
    )
    assert code == 0
    assert calls == ["schedule", "boxes", "settle", "publish", "verify https://site.test"]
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
        verify=lambda site_url: True,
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


def test_the_daily_job_uploads_only_game_logs(monkeypatch: pytest.MonkeyPatch) -> None:
    """Predictions belong to the pre-game task, so the two jobs never share a file."""
    from dispatcher.daily_job import run_from_environment

    monkeypatch.setattr("gamelog.query.load_log_rows", lambda conn, through, *, as_of: [])
    s3 = FakeS3()
    code = run_from_environment(
        _env(),
        conn=FakeConn(live_models=1),
        client=FakeClient(),
        s3=s3,
        now=NOW,
        sync_schedule=lambda conn, client, **kwargs: 1,
        ingest_boxes=lambda conn, client, **kwargs: {"inserted": 0},
        settle=lambda conn, **kwargs: 0,
        verify=lambda site_url: True,
    )
    assert code == 0
    assert {str(call["Key"]) for call in s3.puts} == {
        f"data/v1/public/latest/gamelog/{team}.json" for team in NBA_TEAMS
    }
    for team in NBA_TEAMS:
        key = f"data/v1/public/latest/gamelog/{team}.json"
        call = next(item for item in s3.puts if item["Key"] == key)
        assert call["Bucket"] == _env()["PUBLIC_DATA_BUCKET"]
        assert call["ContentType"] == "application/json"
        assert call["CacheControl"] == LATEST_GAMELOG_CACHE_CONTROL
        assert call["CacheControl"] != TEAM_CACHE_CONTROL
        assert isinstance(call["Body"], bytes)
        assert b'"team": "' + team.encode("ascii") + b'"' in call["Body"]


def test_non_precondition_publish_error_fails_the_job() -> None:
    """A publish S3 error that is not PreconditionFailed exits non-zero."""
    from dispatcher.daily_job import run_from_environment

    def sync_schedule(conn: Any, client: Any, **kwargs: Any) -> int:
        return 1

    def ingest_boxes(conn: Any, client: Any, **kwargs: Any) -> dict[str, int]:
        return {"inserted": 0, "updated": 0, "unchanged": 0, "quarantined": 0, "rejected": 0}

    def settle(conn: Any, **kwargs: Any) -> int:
        return 0

    def publish(conn: Any, **kwargs: Any) -> int:
        raise ClientError(
            {
                "Error": {"Code": "AccessDenied", "Message": "denied"},
                "ResponseMetadata": {"HTTPStatusCode": 403},
            },
            "PutObject",
        )

    code = run_from_environment(
        _env(),
        conn=FakeConn(),
        client=FakeClient(),
        s3=FakeS3(),
        now=NOW,
        sync_schedule=sync_schedule,
        ingest_boxes=ingest_boxes,
        settle=settle,
        publish=publish,
    )
    assert code != 0


def _run_daily(
    env: dict[str, str] | None = None,
    *,
    live_models: int = 1,
    site_ok: bool = True,
) -> int:
    from dispatcher.daily_job import run_from_environment

    return run_from_environment(
        _env() if env is None else env,
        conn=FakeConn(live_models=live_models),
        client=FakeClient(),
        s3=FakeS3(),
        now=NOW,
        sync_schedule=lambda conn, client, **kwargs: 1,
        ingest_boxes=lambda conn, client, **kwargs: {"inserted": 1},
        settle=lambda conn, **kwargs: 0,
        publish=lambda conn, **kwargs: 30,
        verify=lambda site_url: site_ok,
    )


def test_a_finished_run_ends_with_the_line_the_alarm_counts(
    capsys: pytest.CaptureFixture[str],
) -> None:
    from dispatcher.daily_job import DAILY_OK

    assert _run_daily() == 0
    assert capsys.readouterr().out.splitlines()[-1] == DAILY_OK


def test_a_site_that_disagrees_with_itself_fails_the_run(
    capsys: pytest.CaptureFixture[str],
) -> None:
    from dispatcher.daily_job import DAILY_OK

    assert _run_daily(site_ok=False) == 1
    assert DAILY_OK not in capsys.readouterr().out


@pytest.mark.parametrize("missing", ["PUBLIC_DATA_BUCKET", "SITE_URL", "live model"])
def test_a_run_that_skipped_a_stage_does_not_report_success(
    missing: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The silence alarm is what tells us that a run keeps skipping work."""
    from dispatcher.daily_job import DAILY_OK

    env = _env()
    env.pop(missing, None)
    assert _run_daily(env, live_models=0 if missing == "live model" else 1) == 0
    output = capsys.readouterr().out
    assert "skipped" in output
    assert DAILY_OK not in output


def _verify(results: list[int]) -> tuple[bool, list[Any]]:
    from dispatcher.daily_job import verify_site

    steps: list[Any] = []

    def check(argv: list[str]) -> int:
        steps.append(argv)
        return results.pop(0)

    return verify_site("https://site.test", check=check, sleep=steps.append), steps


def test_the_site_check_waits_until_the_cache_has_expired() -> None:
    passed, (waited, argv) = _verify([0])
    assert passed is True
    assert argv == ["--base-url", "https://site.test"]
    assert waited > int(LATEST_GAMELOG_CACHE_CONTROL.partition("max-age=")[2])


def test_a_mismatch_has_to_be_seen_twice() -> None:
    """A pre-game task can replace the home page while the check is reading it."""
    passed, steps = _verify([1, 0])
    assert passed is True
    assert len(steps) == 4
    passed, _steps = _verify([1, 1])
    assert passed is False
