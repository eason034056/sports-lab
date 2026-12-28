"""Daily morning job: schedule, yesterday's boxes, settle, and public JSON."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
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


PREDICTION_FILES: dict[str, bytes] = {
    "data/v1/public/latest/slate.json": b'{"slate":"latest","date_et":"2026-01-16"}\n',
    "data/v1/public/latest/games/7001/12h.json": b'{"game":"latest"}\n',
    "data/v1/public/slates/2026-01-16.json": b'{"slate":"day"}\n',
    "data/v1/public/games/7001/12h.json": b'{"game":"immutable"}\n',
    "data/v1/public/games/7001/12h/v1.json": b'{"game":"versioned"}\n',
    "data/v1/public/gate.json": b'{"gate":1}\n',
    "manifest.json": b'{"version":"v1"}\n',
    "v/v1/public/games/7001/12h.json": b'{"game":"versioned"}\n',
}


def _write_prediction_tree(output_dir: Path) -> None:
    for relative, body in PREDICTION_FILES.items():
        path = output_dir / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)


def _stub_publish_inputs(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_publish_predictions(
        conn: Any,
        output_dir: Path,
        *,
        now: datetime,
        version: str | None = None,
    ) -> None:
        del conn, now, version
        _write_prediction_tree(Path(output_dir))

    monkeypatch.setattr("publish.publish.publish_predictions", fake_publish_predictions)
    monkeypatch.setattr("gamelog.query.load_log_rows", lambda conn, through, *, as_of: [])


def test_publish_public_uploads_cloudfront_gamelog_and_prediction_keys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Team logs land on the CloudFront path the site fetches. Top-level gamelog/ is unused."""
    from dispatcher.daily_job import _publish_public

    _stub_publish_inputs(monkeypatch)
    s3 = FakeS3()
    uploaded = _publish_public(
        FakeConn(),
        now=NOW,
        s3=s3,
        bucket="public-bucket",
        models_bucket="models-bucket",
    )
    expected = set(PREDICTION_FILES) | {
        f"data/v1/public/latest/gamelog/{team}.json" for team in NBA_TEAMS
    }
    keys = {str(call["Key"]) for call in s3.puts}
    assert keys == expected
    assert uploaded == len(expected)
    assert all(not key.startswith("gamelog/") for key in keys)
    assert "gamelog/manifest.json" not in keys
    assert "data/v1/public/gamelog/manifest.json" not in keys
    for team in NBA_TEAMS:
        key = f"data/v1/public/latest/gamelog/{team}.json"
        call = next(item for item in s3.puts if item["Key"] == key)
        assert call["Bucket"] == "public-bucket"
        assert call["ContentType"] == "application/json"
        assert call["CacheControl"] == LATEST_GAMELOG_CACHE_CONTROL
        assert call["CacheControl"] != TEAM_CACHE_CONTROL
        assert isinstance(call["Body"], bytes)
        assert b'"team": "' + team.encode("ascii") + b'"' in call["Body"]


def test_upload_tree_does_not_overwrite_immutable_game_objects(tmp_path: Path) -> None:
    """A re-run leaves existing data/v1/public/games objects unchanged."""
    from dispatcher.daily_job import _upload_tree

    first = tmp_path / "first"
    second = tmp_path / "second"
    _write_prediction_tree(first)
    _write_prediction_tree(second)
    (second / "data/v1/public/games/7001/12h.json").write_bytes(b'{"game":"changed"}\n')
    (second / "data/v1/public/games/7001/12h/v1.json").write_bytes(b'{"game":"changed-v"}\n')
    (second / "data/v1/public/latest/slate.json").write_bytes(b'{"slate":"updated"}\n')
    (second / "data/v1/public/slates/2026-01-16.json").write_bytes(b'{"slate":"updated"}\n')
    (second / "data/v1/public/gate.json").write_bytes(b'{"gate":2}\n')

    s3 = FakeS3()
    first_count = _upload_tree(s3, "public-bucket", first)
    assert first_count == len(PREDICTION_FILES)
    game_puts = [call for call in s3.puts if str(call["Key"]).startswith("data/v1/public/games/")]
    assert game_puts
    assert all(call.get("IfNoneMatch") == "*" for call in game_puts)
    mutable_keys = {
        "data/v1/public/latest/slate.json",
        "data/v1/public/latest/games/7001/12h.json",
        "data/v1/public/slates/2026-01-16.json",
        "data/v1/public/gate.json",
    }
    for call in s3.puts:
        if str(call["Key"]) in mutable_keys:
            assert "IfNoneMatch" not in call

    s3.puts.clear()
    second_count = _upload_tree(s3, "public-bucket", second)
    skipped = {
        "data/v1/public/games/7001/12h.json",
        "data/v1/public/games/7001/12h/v1.json",
    }
    assert second_count == len(PREDICTION_FILES) - len(skipped)
    assert s3.objects["data/v1/public/games/7001/12h.json"] == b'{"game":"immutable"}\n'
    assert s3.objects["data/v1/public/games/7001/12h/v1.json"] == b'{"game":"versioned"}\n'
    assert s3.objects["data/v1/public/latest/slate.json"] == b'{"slate":"updated"}\n'
    assert s3.objects["data/v1/public/slates/2026-01-16.json"] == b'{"slate":"updated"}\n'
    assert s3.objects["data/v1/public/gate.json"] == b'{"gate":2}\n'
    uploaded_keys = {str(call["Key"]) for call in s3.puts}
    assert skipped.isdisjoint(uploaded_keys)
    assert mutable_keys <= uploaded_keys


def test_upload_tree_reraises_non_precondition_s3_errors(tmp_path: Path) -> None:
    """AccessDenied and other S3 errors still fail the upload."""
    from dispatcher.daily_job import _upload_tree

    _write_prediction_tree(tmp_path)
    s3 = FakeS3(fail_on="data/v1/public/latest/slate.json")
    with pytest.raises(ClientError) as caught:
        _upload_tree(s3, "public-bucket", tmp_path)
    assert caught.value.response["Error"]["Code"] == "AccessDenied"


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
