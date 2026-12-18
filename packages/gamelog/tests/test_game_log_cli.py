"""The publish-game-logs command writes outside the checkout or not at all."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from gamelog.cli import main
from ingest.cli import main as ingest_main

REPO_ROOT = Path(__file__).resolve().parents[3]
NOW = datetime(2026, 11, 12, 15, 0, tzinfo=UTC)


class _Conn:
    def __init__(self) -> None:
        self.closed = False

    def execute(self, _sql: str, _params: object) -> _Conn:
        return self

    def fetchall(self) -> list[dict[str, object]]:
        return []

    def close(self) -> None:
        self.closed = True


def test_dry_run_validates_and_writes_nothing(tmp_path: Path, capsys: object) -> None:
    """Dry run still requires a legal output path and leaves that path empty."""
    code = main(
        [
            "publish-game-logs",
            "--through",
            "2026-11-11",
            "--output-dir",
            str(tmp_path),
            "--dry-run",
            "--version",
            "v1",
        ],
        connect=_Conn,
        now=NOW,
    )
    assert code == 0
    assert list(tmp_path.iterdir()) == []
    captured = capsys.readouterr()  # type: ignore[attr-defined]
    assert "dry-run version=v1" in captured.out
    assert "teams=30" in captured.out


def test_publish_writes_thirty_team_files_and_a_manifest(tmp_path: Path) -> None:
    """A real local publish from an empty query still emits every club."""
    code = main(
        [
            "publish-game-logs",
            "--through",
            "2026-11-11",
            "--output-dir",
            str(tmp_path),
            "--version",
            "v1",
        ],
        connect=_Conn,
        now=NOW,
    )
    assert code == 0
    assert (tmp_path / "manifest.json").is_file()
    assert (tmp_path / "v" / "v1" / "ATL.json").is_file()
    assert (tmp_path / "v" / "v1" / "WAS.json").is_file()


def test_missing_destination_and_bad_dates_return_2(capsys: object) -> None:
    """The command refuses to guess a directory or accept a bad through date."""
    assert main(["publish-game-logs", "--through", "2026-11-11"], connect=_Conn) == 2
    assert main(["publish-game-logs", "--through", "2026-02-31", "--dry-run"], connect=_Conn) == 2
    captured = capsys.readouterr()  # type: ignore[attr-defined]
    assert "pass --output-dir or --s3-bucket" in captured.err
    assert "calendar date" in captured.err


def test_checkout_output_and_unsafe_prefix_are_refused(tmp_path: Path, capsys: object) -> None:
    """The path guard and the prefix guard both fail before a write."""
    inside = REPO_ROOT / "spo-191-cli-should-not-exist"
    try:
        code = main(
            ["publish-game-logs", "--through", "2026-11-11", "--output-dir", str(inside)],
            connect=_Conn,
            now=NOW,
        )
        assert code == 2
        assert not inside.exists()
    finally:
        if inside.exists():
            inside.rmdir()
    code = main(
        [
            "publish-game-logs",
            "--through",
            "2026-11-11",
            "--s3-bucket",
            "public-data",
            "--s3-prefix",
            "../secret",
            "--dry-run",
        ],
        connect=_Conn,
        now=NOW,
    )
    assert code == 2
    captured = capsys.readouterr()  # type: ignore[attr-defined]
    assert "s3 prefix" in captured.err


def test_s3_failure_returns_1_without_a_manifest_put(tmp_path: Path) -> None:
    """The CLI reports a failed team upload and does not send the manifest."""

    class _Fake:
        def __init__(self) -> None:
            self.keys: list[str] = []

        def put_object(self, **kwargs: object) -> None:
            key = str(kwargs["Key"])
            if key.endswith("CHI.json"):
                raise RuntimeError("upload failed")
            self.keys.append(key)

    fake = _Fake()
    code = main(
        [
            "publish-game-logs",
            "--through",
            "2026-11-11",
            "--s3-bucket",
            "public-data",
            "--version",
            "v1",
        ],
        connect=_Conn,
        s3_client=fake,
        now=NOW,
    )
    assert code == 1
    assert all(not key.endswith("manifest.json") for key in fake.keys)


def test_ingest_subcommand_reaches_the_same_publisher(tmp_path: Path) -> None:
    """``ingest publish-game-logs`` is the nightly entry point."""
    code = ingest_main(
        [
            "publish-game-logs",
            "--through",
            "2026-11-11",
            "--output-dir",
            str(tmp_path),
            "--version",
            "v9",
            "--dry-run",
        ],
        connect=_Conn,
        now=NOW,
    )
    assert code == 0
    assert list(tmp_path.iterdir()) == []
