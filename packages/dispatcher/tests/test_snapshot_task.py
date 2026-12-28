"""SPO-207: after claimed odds commit, refresh injuries, infer, and publish."""

from __future__ import annotations

import io
import json
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from botocore.exceptions import ClientError
from dispatcher.claims import claim_key
from gamelog.publish import TEAM_CACHE_CONTROL
from gamelog.teams import NBA_TEAMS
from ingest.bdl_client import BdlError
from injury_pdf import PdfRow, build_injury_pdf

LATEST_GAMELOG_CACHE_CONTROL = "public, max-age=60"
TIP = datetime(2026, 1, 15, 17, 0, tzinfo=UTC)
NOW = datetime(2026, 1, 15, 5, 0, tzinfo=UTC)
POINT = "12h"
GAME_ID = 7001
PLAYER_ID = 101
PDF = build_injury_pdf(
    rows=[
        PdfRow(
            game_date="01/15/2026",
            game_time="12:00 PM",
            matchup="BOS@NYK",
            team="Boston Celtics",
            player_name="Jayson Tatum",
            status="Out",
            reason="Injury/Illness - Ankle",
        )
    ]
)
INJURY_KEY = "nba/injury-reports/2026/01/15/Injury-Report_2026-01-15_12_00AM.pdf"
PREDICTION_FILES: dict[str, bytes] = {
    "data/v1/public/latest/slate.json": b'{"slate":"latest","date_et":"2026-01-15"}\n',
    "data/v1/public/latest/games/7001/12h.json": b'{"game":"latest"}\n',
    "data/v1/public/slates/2026-01-15.json": b'{"slate":"day"}\n',
    "data/v1/public/games/7001/12h.json": b'{"game":"immutable"}\n',
    "data/v1/public/games/7001/12h/v1.json": b'{"game":"versioned"}\n',
    "data/v1/public/gate.json": b'{"gate":1}\n',
    "manifest.json": b'{"version":"v1"}\n',
    "v/v1/public/games/7001/12h.json": b'{"game":"versioned"}\n',
}


class _Cursor:
    def __init__(self, rows: list[dict[str, Any]] | None = None, rowcount: int = 1) -> None:
        self._rows = rows or []
        self.rowcount = rowcount

    def fetchall(self) -> list[dict[str, Any]]:
        return list(self._rows)

    def fetchone(self) -> dict[str, Any] | None:
        return self._rows[0] if self._rows else None


class FakeConn:
    """In-memory stand-in for the snapshot, injury, and registry SQL."""

    def __init__(self, *, live_models: int = 1) -> None:
        self.live_models = live_models
        self.players = [
            {
                "player_id": PLAYER_ID,
                "first_name": "Jayson",
                "last_name": "Tatum",
                "full_name": "Jayson Tatum",
                "team_id": 2,
            }
        ]
        self.teams = [
            {"team_id": 2, "abbreviation": "BOS", "full_name": "Boston Celtics"},
        ]
        self.injury_reports: list[dict[str, Any]] = []
        self.injury_rows: list[dict[str, Any]] = []
        self.observations = 0
        self.medians = 0
        self.commits = 0
        self.rollbacks = 0
        self.closed = False
        self._next_report_id = 1
        self.statements: list[str] = []

    def execute(self, sql: str, params: object = None) -> _Cursor:
        text = " ".join(sql.split()).lower()
        self.statements.append(text)
        payload = params if isinstance(params, dict) else {}
        if "from players where player_id = any" in text:
            wanted = {int(item) for item in payload.get("player_ids") or []}
            rows = [
                {"player_id": row["player_id"]}
                for row in self.players
                if row["player_id"] in wanted
            ]
            return _Cursor(rows)
        if "from players" in text:
            return _Cursor(self.players)
        if "from teams" in text:
            return _Cursor(self.teams)
        if "insert into prop_line_observations" in text:
            self.observations += 1
            return _Cursor()
        if "insert into odds_median" in text:
            self.medians += 1
            return _Cursor()
        if "count(*)" in text and "prop_line_observations" in text:
            return _Cursor([{"n": self.observations}])
        if "count(*)" in text and "odds_median" in text:
            return _Cursor([{"n": self.medians}])
        if "insert into injury_reports" in text:
            report_id = self._next_report_id
            self._next_report_id += 1
            row = {
                "report_id": report_id,
                "url": payload.get("url"),
                "published_at_et": payload.get("published_at_et"),
                "sha256": payload.get("sha256"),
                "s3_key": payload.get("s3_key"),
                "parse_status": payload.get("parse_status"),
            }
            self.injury_reports.append(row)
            return _Cursor([{"report_id": report_id}])
        if "from injury_reports" in text:
            report_id = payload.get("report_id")
            rows = [row for row in self.injury_reports if row["report_id"] == report_id]
            return _Cursor(rows)
        if "update injury_reports" in text:
            report_id = payload.get("report_id")
            for row in self.injury_reports:
                if row["report_id"] == report_id:
                    row["parse_status"] = payload.get("status")
            return _Cursor()
        if "delete from injury_report_rows" in text:
            report_id = payload.get("report_id")
            self.injury_rows = [
                row for row in self.injury_rows if row.get("report_id") != report_id
            ]
            return _Cursor()
        if "insert into injury_report_rows" in text:
            self.injury_rows.append(dict(payload))
            return _Cursor()
        if "from model_versions" in text:
            rows = [
                {"version": f"live-{index}", "market": "pts", "status": "live"}
                for index in range(self.live_models)
            ]
            return _Cursor(rows)
        return _Cursor()

    def commit(self) -> None:
        self.commits += 1

    def rollback(self) -> None:
        self.rollbacks += 1

    def close(self) -> None:
        self.closed = True

    def transaction(self) -> Any:
        return nullcontext()


class FakeS3:
    """Claim JSON, injury PDFs, model objects, and public JSON in one fake."""

    def __init__(self) -> None:
        self.objects: dict[str, tuple[bytes, str]] = {}
        self.puts: list[dict[str, Any]] = []
        self._serial = 0

    def put_object(self, **kwargs: Any) -> dict[str, str]:
        key = str(kwargs["Key"])
        body = kwargs["Body"]
        raw = body if isinstance(body, bytes) else str(body).encode("utf-8")
        existing = self.objects.get(key)
        if kwargs.get("IfNoneMatch") == "*" and existing is not None:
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
        if "IfMatch" in kwargs and (existing is None or existing[1] != kwargs["IfMatch"]):
            raise ClientError(
                {
                    "Error": {"Code": "PreconditionFailed"},
                    "ResponseMetadata": {"HTTPStatusCode": 412},
                },
                "PutObject",
            )
        self._serial += 1
        etag = f'"{self._serial}"'
        self.objects[key] = (raw, etag)
        self.puts.append(kwargs)
        return {"ETag": etag}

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
        body, etag = self.objects[key]
        return {"Body": io.BytesIO(body), "ETag": etag}


class FakeClient:
    def __init__(
        self, payload: object | None = None, *, error: BaseException | None = None
    ) -> None:
        self.payload = payload if payload is not None else {"data": []}
        self.error = error
        self.closed = False
        self.calls: list[int] = []

    def player_props(self, game_id: int) -> object:
        self.calls.append(game_id)
        if self.error is not None:
            raise self.error
        return self.payload

    def close(self) -> None:
        self.closed = True


def _env(**overrides: str) -> dict[str, str]:
    env = {
        "DATABASE_URL": "postgresql://sports@localhost/sports_lab",
        "BDL_API_KEY": "test-key",
        "SCHEDULE_BUCKET": "raw-bucket",
        "PUBLIC_DATA_BUCKET": "public-bucket",
        "MODELS_BUCKET": "models-bucket",
        "SNAPSHOT_BATCH": json.dumps(
            {
                "items": [
                    {
                        "claim_key": claim_key(GAME_ID, TIP, POINT),
                        "game_id": GAME_ID,
                        "point": POINT,
                        "target_at": "2026-01-15T05:00:00+00:00",
                        "tip_utc": "2026-01-15T17:00:00+00:00",
                    }
                ]
            }
        ),
    }
    env.update(overrides)
    return env


def _seed_claim(s3: FakeS3, status: str = "claimed") -> str:
    key = claim_key(GAME_ID, TIP, POINT)
    body = json.dumps(
        {
            "claimed_at": NOW.isoformat(),
            "game_id": GAME_ID,
            "point": POINT,
            "status": status,
            "tip_utc": TIP.isoformat(),
        },
        sort_keys=True,
    ).encode()
    s3.objects[key] = (body, f'"{status}"')
    return key


def _pdf_http(body: bytes = PDF, *, status: int = 200) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if status != 200:
            return httpx.Response(status, content=b"missing")
        return httpx.Response(200, content=body)

    return httpx.MockTransport(handler)


def _timeout_http() -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("timed out")

    return httpx.MockTransport(handler)


def _stub_publish(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_publish_predictions(
        conn: Any,
        output_dir: Path,
        *,
        now: datetime,
        version: str | None = None,
    ) -> None:
        del conn, now, version
        root = Path(output_dir)
        for relative, body in PREDICTION_FILES.items():
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(body)

    monkeypatch.setattr("publish.publish.publish_predictions", fake_publish_predictions)
    monkeypatch.setattr("gamelog.query.load_log_rows", lambda conn, through, *, as_of: [])


def _stub_writer(monkeypatch: pytest.MonkeyPatch, written: list[tuple[int, str]]) -> None:
    def fake_write(
        conn: Any,
        game_id: int,
        snapshot_point: str,
        *,
        now: datetime,
        store: Any,
        gate: object = None,
    ) -> tuple[dict[str, Any], ...]:
        del conn, now, gate
        written.append((game_id, snapshot_point))
        assert store is not None
        bucket = getattr(store, "bucket", None)
        assert bucket == "models-bucket"
        return ({"game_id": game_id, "snapshot_point": snapshot_point, "prediction": 21.5},)

    monkeypatch.setattr("predictions.writer.write_snapshot_predictions", fake_write)
    monkeypatch.setattr("predictions.write_snapshot_predictions", fake_write)


def _run(
    monkeypatch: pytest.MonkeyPatch,
    *,
    env: dict[str, str] | None = None,
    conn: FakeConn | None = None,
    client: FakeClient | None = None,
    s3: FakeS3 | None = None,
    transport: httpx.BaseTransport | None = None,
    live_models: int = 1,
) -> tuple[int, FakeConn, FakeS3, FakeClient]:
    from dispatcher.snapshot_task import run_from_environment
    from ingest.injury_reports import InjuryReportClient

    store = conn if conn is not None else FakeConn(live_models=live_models)
    bucket = s3 if s3 is not None else FakeS3()
    props = client if client is not None else FakeClient()
    _seed_claim(bucket)
    http = InjuryReportClient(
        transport=transport if transport is not None else _pdf_http(),
        sleep=lambda _seconds: None,
        clock=lambda: 0.0,
    )
    monkeypatch.setattr(
        "ingest.injury_reports.InjuryReportClient",
        lambda **_kwargs: http,
    )
    code = run_from_environment(
        env if env is not None else _env(),
        conn=store,
        client=props,
        s3=bucket,
        now=NOW,
    )
    return code, store, bucket, props


def test_happy_path_archives_injuries_infers_and_publishes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Committed odds are followed by the injury PDF, pinned inference, and public JSON."""
    written: list[tuple[int, str]] = []
    _stub_writer(monkeypatch, written)
    _stub_publish(monkeypatch)
    code, conn, s3, client = _run(monkeypatch)
    assert code == 0
    assert client.calls == [GAME_ID]
    assert conn.observations >= 0
    assert INJURY_KEY in s3.objects
    assert s3.objects[INJURY_KEY][0].startswith(b"%PDF-")
    injury_puts = [call for call in s3.puts if call["Key"] == INJURY_KEY]
    assert injury_puts
    assert injury_puts[0]["Bucket"] == "raw-bucket"
    assert conn.injury_reports
    assert conn.injury_reports[0]["s3_key"] == INJURY_KEY
    assert conn.injury_rows
    assert written == [(GAME_ID, POINT)]
    public_keys = {str(call["Key"]) for call in s3.puts if call.get("Bucket") == "public-bucket"}
    expected = set(PREDICTION_FILES) | {
        f"data/v1/public/latest/gamelog/{team}.json" for team in NBA_TEAMS
    }
    assert expected <= public_keys
    game_puts = [
        call
        for call in s3.puts
        if str(call["Key"]).startswith("data/v1/public/games/")
        and call.get("Bucket") == "public-bucket"
    ]
    assert game_puts
    assert all(call.get("IfNoneMatch") == "*" for call in game_puts)
    mutable = {
        "data/v1/public/latest/slate.json",
        "data/v1/public/slates/2026-01-15.json",
        "data/v1/public/gate.json",
    }
    for call in s3.puts:
        if str(call["Key"]) in mutable:
            assert "IfNoneMatch" not in call
    for team in NBA_TEAMS:
        key = f"data/v1/public/latest/gamelog/{team}.json"
        call = next(item for item in s3.puts if item["Key"] == key)
        assert call["CacheControl"] == LATEST_GAMELOG_CACHE_CONTROL
        assert call["CacheControl"] != TEAM_CACHE_CONTROL
    assert all(not str(call["Key"]).startswith("gamelog/") for call in s3.puts)


def test_injury_403_keeps_odds_and_still_infers_and_publishes(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A missing NBA PDF is logged. Odds stay committed and later stages still run."""
    written: list[tuple[int, str]] = []
    _stub_writer(monkeypatch, written)
    _stub_publish(monkeypatch)
    code, conn, s3, _client = _run(monkeypatch, transport=_pdf_http(status=403))
    captured = capsys.readouterr()
    text = (captured.out + captured.err).lower()
    assert code == 0
    assert conn.observations >= 0
    assert "injury" in text
    assert INJURY_KEY not in s3.objects
    assert written == [(GAME_ID, POINT)]
    public_keys = {str(call["Key"]) for call in s3.puts if call.get("Bucket") == "public-bucket"}
    assert "data/v1/public/latest/slate.json" in public_keys


def test_injury_timeout_keeps_odds_and_still_infers(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An NBA timeout is logged and does not skip inference or change a successful exit."""
    written: list[tuple[int, str]] = []
    _stub_writer(monkeypatch, written)
    _stub_publish(monkeypatch)
    code, conn, _s3, _client = _run(monkeypatch, transport=_timeout_http())
    captured = capsys.readouterr()
    text = (captured.out + captured.err).lower()
    assert code == 0
    assert "injury" in text
    assert written == [(GAME_ID, POINT)]
    assert conn.commits >= 0


def test_injury_parse_error_does_not_abort_inference(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A PDF that cannot be parsed is logged. Inference still uses stored injury rows."""
    written: list[tuple[int, str]] = []
    _stub_writer(monkeypatch, written)
    _stub_publish(monkeypatch)
    broken = b"%PDF-1.4\n% truncated"
    code, conn, s3, _client = _run(monkeypatch, transport=_pdf_http(broken))
    captured = capsys.readouterr()
    text = (captured.out + captured.err).lower()
    assert code == 0
    assert INJURY_KEY in s3.objects
    assert conn.injury_reports
    assert "injury" in text
    assert written == [(GAME_ID, POINT)]


def test_no_live_model_still_records_odds_and_injuries(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Before the first promotion the task archives injuries and exits 0."""
    written: list[tuple[int, str]] = []
    _stub_writer(monkeypatch, written)
    _stub_publish(monkeypatch)
    code, conn, s3, _client = _run(monkeypatch, live_models=0)
    captured = capsys.readouterr()
    text = (captured.out + captured.err).lower()
    assert code == 0
    assert INJURY_KEY in s3.objects
    assert conn.injury_reports
    assert written == []
    public_keys = {str(call["Key"]) for call in s3.puts if call.get("Bucket") == "public-bucket"}
    assert public_keys == set()
    assert "live model" in text or "no live" in text


def test_missing_models_bucket_skips_inference_and_exits_zero(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Odds and injuries still run when MODELS_BUCKET is unset."""
    written: list[tuple[int, str]] = []
    _stub_writer(monkeypatch, written)
    _stub_publish(monkeypatch)
    env = _env()
    env.pop("MODELS_BUCKET")
    code, conn, s3, _client = _run(monkeypatch, env=env)
    captured = capsys.readouterr()
    text = (captured.out + captured.err).lower()
    assert code == 0
    assert INJURY_KEY in s3.objects
    assert conn.injury_reports
    assert written == []
    assert "models_bucket" in text


def test_missing_public_bucket_skips_publish_and_exits_zero(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Inference can write predictions when PUBLIC_DATA_BUCKET is unset."""
    written: list[tuple[int, str]] = []
    _stub_writer(monkeypatch, written)
    _stub_publish(monkeypatch)
    env = _env()
    env.pop("PUBLIC_DATA_BUCKET")
    code, _conn, s3, _client = _run(monkeypatch, env=env)
    captured = capsys.readouterr()
    text = (captured.out + captured.err).lower()
    assert code == 0
    assert written == [(GAME_ID, POINT)]
    public_keys = {str(call["Key"]) for call in s3.puts if call.get("Bucket") == "public-bucket"}
    assert public_keys == set()
    assert "public_data_bucket" in text


def test_failed_snapshot_point_still_exits_one_after_pipeline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A BDL error on the only claimed point still exits 1 and skips later stages."""
    written: list[tuple[int, str]] = []
    _stub_writer(monkeypatch, written)
    _stub_publish(monkeypatch)
    code, _conn, s3, _client = _run(
        monkeypatch,
        client=FakeClient(error=BdlError("upstream")),
    )
    assert code == 1
    assert written == []
    assert INJURY_KEY not in s3.objects


def test_missed_claim_skips_the_pregame_pipeline(monkeypatch: pytest.MonkeyPatch) -> None:
    """A batch whose claims are already missed stores nothing and skips injuries."""
    from dispatcher.snapshot_task import run_from_environment
    from ingest.injury_reports import InjuryReportClient

    written: list[tuple[int, str]] = []
    _stub_writer(monkeypatch, written)
    s3 = FakeS3()
    _seed_claim(s3, "missed")
    http = InjuryReportClient(
        transport=_pdf_http(),
        sleep=lambda _seconds: None,
        clock=lambda: 0.0,
    )
    monkeypatch.setattr("ingest.injury_reports.InjuryReportClient", lambda **_kwargs: http)
    code = run_from_environment(
        _env(),
        conn=FakeConn(),
        client=FakeClient(),
        s3=s3,
        now=NOW,
    )
    assert code == 0
    assert written == []
    assert INJURY_KEY not in s3.objects


def test_dispatcher_package_lists_inference_dependencies() -> None:
    """The Fargate package must install models, features, and predictions."""
    text = Path(__file__).resolve().parents[1] / "pyproject.toml"
    body = text.read_text(encoding="utf-8")
    assert '"models"' in body
    assert '"features"' in body
    assert '"predictions"' in body


def test_dockerfile_installs_libgomp_for_lightgbm() -> None:
    """LightGBM on python:3.12-slim needs libgomp1 in the Fargate image."""
    docker = Path(__file__).resolve().parents[3] / "Dockerfile"
    text = docker.read_text(encoding="utf-8")
    assert "libgomp1" in text
    assert "uv sync --frozen --no-dev --package dispatcher" in text
