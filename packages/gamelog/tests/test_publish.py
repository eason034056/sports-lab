"""Local manifest swaps and S3 uploads stay atomic."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from gamelog.build import build_team_log
from gamelog.paths import PublishPathError
from gamelog.publish import (
    CONTENT_TYPE,
    MANIFEST_CACHE_CONTROL,
    TEAM_CACHE_CONTROL,
    ActiveVersionError,
    LocalDirectoryTarget,
    S3Target,
    build_manifest,
    documents_from,
    public_gamelog_key,
)
from gamelog.schema import GameLogSchemaError, validate_team_log
from gamelog.teams import NBA_TEAMS

REPO_ROOT = Path(__file__).resolve().parents[3]


def _bundle(version: str, rows: list[dict[str, object]] | None = None) -> tuple[dict, dict]:
    logs = build_team_log(rows or [], "2026-11-11")
    documents = documents_from(logs)
    manifest = build_manifest(version, "2026-11-11")
    return documents, manifest


def _nyk_row() -> dict[str, object]:
    return {
        "player": "Casey North",
        "player_id": 1,
        "position": "G",
        "team": "NYK",
        "game_id": 1,
        "date_et": "2026-11-10",
        "home_abbr": "NYK",
        "away_abbr": "BOS",
        "minutes": 30,
        "pts": 22,
        "reb": 4,
        "ast": 8,
        "fg3m": 3,
        "stl": 1,
        "blk": 0,
    }


class _FailOnChi(LocalDirectoryTarget):
    """Raise while writing CHI so later files and the manifest stay unwritten."""

    def write_team(self, path: Path, text: str) -> None:
        if path.name == "CHI.json":
            raise OSError("disk full")
        super().write_team(path, text)


class _MissingManifest(Exception):
    """Stand-in for an S3 NoSuchKey on the manifest."""

    def __init__(self) -> None:
        super().__init__("missing")
        self.response = {"Error": {"Code": "NoSuchKey", "Message": "missing"}}


class _Body:
    def __init__(self, payload: bytes) -> None:
        self.payload = payload

    def read(self) -> bytes:
        return self.payload


class _FakeS3:
    def __init__(self, fail_on: str | None = None) -> None:
        self.calls: list[dict[str, object]] = []
        self.fail_on = fail_on
        self.objects: dict[str, bytes] = {}

    def get_object(self, **kwargs: object) -> dict[str, object]:
        key = str(kwargs["Key"])
        body = self.objects.get(key)
        if body is None:
            raise _MissingManifest()
        return {"Body": _Body(body)}

    def put_object(self, **kwargs: object) -> None:
        key = str(kwargs["Key"])
        if self.fail_on is not None and key.endswith(self.fail_on):
            raise RuntimeError("upload failed")
        raw = kwargs["Body"]
        self.objects[key] = raw if isinstance(raw, bytes) else str(raw).encode()
        self.calls.append(dict(kwargs))


def test_two_publishes_swap_the_manifest_and_keep_the_previous_version(tmp_path: Path) -> None:
    """The second version becomes current and the first directory stays intact."""
    empty_docs, empty_manifest = _bundle("v1")
    filled_docs, filled_manifest = _bundle("v2", [_nyk_row()])
    target = LocalDirectoryTarget(tmp_path)
    target.publish("v1", empty_docs, empty_manifest)
    target.publish("v2", filled_docs, filled_manifest)
    manifest = json.loads((tmp_path / "manifest.json").read_text())
    assert manifest["version"] == "v2"
    assert manifest["files"]["NYK"] == "v/v2/NYK.json"
    previous = json.loads((tmp_path / "v" / "v1" / "NYK.json").read_text())
    current = json.loads((tmp_path / "v" / "v2" / "NYK.json").read_text())
    assert previous["players"] == []
    assert current["players"][0]["player"] == "Casey North"
    for team in NBA_TEAMS:
        validate_team_log(json.loads((tmp_path / "v" / "v2" / f"{team}.json").read_text()))
    assert list(tmp_path.rglob("*.tmp")) == []


def test_a_mid_publish_failure_leaves_the_previous_manifest_in_place(tmp_path: Path) -> None:
    """CHI failing after ATL does not replace manifest.json."""
    empty_docs, empty_manifest = _bundle("v1")
    filled_docs, filled_manifest = _bundle("v2", [_nyk_row()])
    LocalDirectoryTarget(tmp_path).publish("v1", empty_docs, empty_manifest)
    before = (tmp_path / "manifest.json").read_bytes()
    inode = (tmp_path / "manifest.json").stat().st_ino
    with pytest.raises(OSError, match="disk full"):
        _FailOnChi(tmp_path).publish("v2", filled_docs, filled_manifest)
    assert (tmp_path / "manifest.json").read_bytes() == before
    assert (tmp_path / "manifest.json").stat().st_ino == inode
    assert json.loads(before)["version"] == "v1"
    assert (tmp_path / "v" / "v2" / "CHA.json").is_file()
    assert not (tmp_path / "v" / "v2" / "CHI.json").exists()
    assert list(tmp_path.rglob("*.tmp")) == []


def test_an_invalid_document_does_not_create_a_version_or_touch_the_manifest(
    tmp_path: Path,
) -> None:
    """Schema validation runs before any team file is written."""
    empty_docs, empty_manifest = _bundle("v1")
    LocalDirectoryTarget(tmp_path).publish("v1", empty_docs, empty_manifest)
    before = (tmp_path / "manifest.json").read_bytes()
    bad = {team: dict(empty_docs[team]) for team in NBA_TEAMS}
    bad["ATL"] = {
        "through": "2026-11-11",
        "team": "ATL",
        "players": [{"player": "Casey North", "position": "SG", "games": []}],
    }
    filled_manifest = build_manifest("v2", "2026-11-11")
    with pytest.raises(GameLogSchemaError):
        LocalDirectoryTarget(tmp_path).publish("v2", bad, filled_manifest)
    assert (tmp_path / "manifest.json").read_bytes() == before
    assert not (tmp_path / "v" / "v2").exists()


def test_output_inside_the_checkout_is_refused(tmp_path: Path) -> None:
    """A path in the work tree, a .. path, and a symlink to it create nothing."""
    documents, manifest = _bundle("v1")
    blocked = REPO_ROOT / "spo-191-should-not-exist"
    dotted = REPO_ROOT / "packages" / ".." / "spo-191-dot"
    link = tmp_path / "checkout"
    link.symlink_to(REPO_ROOT)
    try:
        for path in (blocked, dotted, link / "out"):
            with pytest.raises(PublishPathError):
                LocalDirectoryTarget(path).publish("v1", documents, manifest)
        assert not blocked.exists()
        assert not (REPO_ROOT / "spo-191-dot").exists()
        assert not (REPO_ROOT / "out").exists()
    finally:
        for path in (blocked, REPO_ROOT / "spo-191-dot", REPO_ROOT / "out"):
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
            elif path.exists():
                path.unlink()


def test_s3_uploads_every_team_before_the_manifest() -> None:
    """Team objects use the immutable cache policy. The manifest is last and short."""
    client = _FakeS3()
    documents, manifest = _bundle("v1", [_nyk_row()])
    S3Target(client, "public-data", "gamelog").publish("v1", documents, manifest)
    keys = [str(call["Key"]) for call in client.calls]
    assert keys[-1] == "gamelog/manifest.json"
    assert keys[:-1] == [f"gamelog/v/v1/{team}.json" for team in NBA_TEAMS]
    for call in client.calls[:-1]:
        assert call["ContentType"] == CONTENT_TYPE
        assert call["CacheControl"] == TEAM_CACHE_CONTROL
        assert call["Bucket"] == "public-data"
    manifest_call = client.calls[-1]
    assert manifest_call["CacheControl"] == MANIFEST_CACHE_CONTROL
    assert manifest_call["ContentType"] == CONTENT_TYPE
    body = manifest_call["Body"]
    assert isinstance(body, bytes)
    assert json.loads(body)["version"] == "v1"


def test_s3_failure_does_not_upload_the_manifest() -> None:
    """A team put that raises aborts before the manifest key is sent."""
    client = _FakeS3(fail_on="CHI.json")
    documents, manifest = _bundle("v1")
    with pytest.raises(RuntimeError, match="upload failed"):
        S3Target(client, "public-data").publish("v1", documents, manifest)
    keys = [str(call["Key"]) for call in client.calls]
    assert keys == [f"gamelog/v/v1/{team}.json" for team in ("ATL", "BKN", "BOS", "CHA")]
    assert all(not key.endswith("manifest.json") for key in keys)


def test_republishing_the_active_version_leaves_the_files_untouched(tmp_path: Path) -> None:
    """A second write of the live version raises before any team file changes."""
    filled, manifest = _bundle("v1", [_nyk_row()])
    LocalDirectoryTarget(tmp_path).publish("v1", filled, manifest)
    before_manifest = (tmp_path / "manifest.json").read_bytes()
    before_nyk = (tmp_path / "v" / "v1" / "NYK.json").read_bytes()
    inode = (tmp_path / "manifest.json").stat().st_ino
    empty, _same = _bundle("v1")
    with pytest.raises(ActiveVersionError, match="refusing to overwrite the active version v1"):
        LocalDirectoryTarget(tmp_path).publish("v1", empty, manifest)
    assert (tmp_path / "manifest.json").read_bytes() == before_manifest
    assert (tmp_path / "manifest.json").stat().st_ino == inode
    assert (tmp_path / "v" / "v1" / "NYK.json").read_bytes() == before_nyk
    assert json.loads(before_nyk)["players"][0]["player"] == "Casey North"
    assert list(tmp_path.rglob("*.tmp")) == []


def test_s3_refuses_to_overwrite_the_active_version() -> None:
    """The live S3 version is left in place, and a new version may still publish."""
    client = _FakeS3()
    filled, manifest = _bundle("v1", [_nyk_row()])
    target = S3Target(client, "public-data", "gamelog")
    target.publish("v1", filled, manifest)
    stored = dict(client.objects)
    calls = len(client.calls)
    empty, _same = _bundle("v1")
    with pytest.raises(ActiveVersionError, match="refusing to overwrite the active version v1"):
        target.publish("v1", empty, manifest)
    assert client.objects == stored
    assert len(client.calls) == calls
    assert json.loads(client.objects["gamelog/manifest.json"])["version"] == "v1"
    nxt, nxt_manifest = _bundle("v2", [_nyk_row()])
    target.publish("v2", nxt, nxt_manifest)
    assert json.loads(client.objects["gamelog/manifest.json"])["version"] == "v2"
    previous = json.loads(client.objects["gamelog/v/v1/NYK.json"])
    assert previous["players"][0]["player"] == "Casey North"


def test_s3_prefix_rejects_parent_segments() -> None:
    """A prefix of .. must not be turned into a key above the bucket root."""
    with pytest.raises(PublishPathError):
        S3Target(_FakeS3(), "public-data", "../secret")


def test_public_gamelog_key_uses_the_slate_date() -> None:
    """CloudFront team files sit under the slate date the Event page requests."""
    assert public_gamelog_key("2026-12-26", "POR") == "data/v1/public/gamelog/2026-12-26/POR.json"
