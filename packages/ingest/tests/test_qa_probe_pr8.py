"""QA probes for the injury PDF fetcher: magic bytes, checkout root, and pace."""

from __future__ import annotations

import os
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from ingest.cli import main
from ingest.injury_reports import InjuryReportClient, InjuryReportError, fetch_injury_report
from ingest.schedule import LocalSchedulePublisher, path_inside_repository

REPO_ROOT = Path(__file__).resolve().parents[3]
_FIXTURES = Path(__file__).resolve().parent / "fixtures" / "synthetic"
PDF = (_FIXTURES / "injury_report.txt").read_bytes()
HTML = (_FIXTURES / "not_a_pdf.txt").read_bytes()
TARGET = datetime(2026, 1, 15, 17, 0, tzinfo=UTC)


class _S3:
    """Records PutObject calls. No network."""

    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    def put_object(self, **kwargs: object) -> None:
        self.calls.append(kwargs)


def _client(
    handler: Callable[[httpx.Request], httpx.Response],
) -> tuple[InjuryReportClient, list[str]]:
    requested: list[str] = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        requested.append(str(request.url))
        return handler(request)

    client = InjuryReportClient(
        transport=httpx.MockTransport(wrapped),
        sleep=lambda _seconds: None,
        clock=lambda: 0.0,
    )
    return client, requested


def _html(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, content=HTML, headers={"content-type": "text/html"})


def _pdf(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, content=PDF, headers={"content-type": "application/pdf"})


def _rows(conn: object) -> int:
    row = conn.execute("SELECT count(*) AS n FROM injury_reports").fetchone()  # type: ignore[attr-defined]
    return int(row["n"])


def _refuse(conn: object, local_dir: Path) -> None:
    """The checkout path must fail before any request or archive write."""
    client, requested = _client(_pdf)
    s3 = _S3()
    try:
        with pytest.raises(ValueError, match="git"):
            fetch_injury_report(
                TARGET,
                client=client,
                s3_client=s3,
                bucket="raw-bucket",
                conn=conn,
                local_dir=local_dir,
            )
        assert requested == []
        assert s3.calls == []
        assert _rows(conn) == 0
    finally:
        client.close()


def test_html_200_is_not_archived(conn: object) -> None:
    """A 200 whose bytes are not a PDF is an error. S3 and injury_reports stay empty."""
    for name in ("injury_report.txt", "injury_report_revised.txt"):
        assert (_FIXTURES / name).read_bytes().startswith(b"%PDF-")
    client, requested = _client(_html)
    s3 = _S3()
    try:
        with pytest.raises(InjuryReportError):
            fetch_injury_report(
                TARGET,
                client=client,
                s3_client=s3,
                bucket="raw-bucket",
                conn=conn,
            )
        assert len(requested) == 1
        assert s3.calls == []
        assert _rows(conn) == 0
    finally:
        client.close()


def test_checkout_root_is_refused_before_http(conn: object) -> None:
    """The git work tree itself is inside the repository."""
    assert path_inside_repository(REPO_ROOT)
    _refuse(conn, REPO_ROOT)


def test_symlink_to_checkout_root_is_refused_before_http(conn: object, tmp_path: Path) -> None:
    """A symlink whose target is the checkout root is refused before any request."""
    link = tmp_path / "repo-root"
    link.symlink_to(REPO_ROOT)
    assert path_inside_repository(link)
    _refuse(conn, link)


def test_dotdot_checkout_root_is_refused_before_http(conn: object) -> None:
    """A ``packages/..`` path that normalizes to the checkout root is refused."""
    dotted = REPO_ROOT / "packages" / ".."
    assert path_inside_repository(dotted)
    _refuse(conn, dotted)


def test_relative_checkout_root_is_refused_before_http(conn: object) -> None:
    """A relative path that normalizes to the checkout root is refused."""
    relative = Path(os.path.relpath(REPO_ROOT, Path.cwd()))
    assert path_inside_repository(relative)
    _refuse(conn, relative)


def test_cli_checkout_root_exits_before_http_and_s3(
    conn: object, capsys: pytest.CaptureFixture[str]
) -> None:
    """``injury-report --out <checkout>`` exits 2 and does not fetch or upload."""
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(str(request.url))
        return _pdf(request)

    s3 = _S3()
    code = main(
        [
            "injury-report",
            "--at",
            "2026-01-15T17:00:00Z",
            "--s3-bucket",
            "raw-bucket",
            "--out",
            str(REPO_ROOT),
        ],
        env={},
        connect=lambda: conn,
        s3_client=s3,
        transport=httpx.MockTransport(handler),
        sleep=lambda _seconds: None,
        monotonic=lambda: 0.0,
        commit=False,
    )
    captured = capsys.readouterr()
    assert code == 2
    assert "git" in captured.err
    assert requested == []
    assert s3.calls == []
    assert _rows(conn) == 0


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_non_finite_min_interval_is_rejected(value: float) -> None:
    """NaN must not skip the throttle, and infinity must not sleep forever."""
    with pytest.raises(ValueError, match=r"finite.*1\.0"):
        InjuryReportClient(min_interval=value, transport=httpx.MockTransport(_pdf))


def test_schedule_publisher_still_writes_outside_the_checkout(tmp_path: Path) -> None:
    """Rejecting the checkout root does not block a file outside the work tree."""
    path = tmp_path / "schedule.json"
    LocalSchedulePublisher(path).publish({"generated_at": "2026-01-15T17:00:00+00:00", "games": []})
    assert path.is_file()
    assert not path_inside_repository(tmp_path)
    inside = REPO_ROOT / "packages" / "ingest" / "src" / "ingest" / "schedule.py"
    assert path_inside_repository(inside)
