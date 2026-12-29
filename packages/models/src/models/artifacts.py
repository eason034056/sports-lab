"""Write and read model bundles outside the git worktree.

A bundle is a ``manifest.json`` plus one native text file per submodel.
The manifest records a SHA-256 checksum for every model file. Loading
recomputes those checksums and rejects a file that does not match. It also
rejects a model trained on another ``FEATURE_VERSION``: the column names can
be the same while the values mean something else.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from pathlib import Path
from urllib.parse import unquote, urlparse
from urllib.request import url2pathname

from features.contract import FEATURE_VERSION

_REQUIRED = (
    "schema_version",
    "version",
    "market",
    "family",
    "variant",
    "feature_names",
    "feature_hash",
    "trained_through",
    "code_sha",
    "hyperparams",
    "snapshot_models",
    "checksums",
)

# Bundles saved before manifests had ``feature_version`` are version 1, except
# the ones trained on these commits.
_UNSTAMPED_VERSIONS = {"02e5774da9cd6f4e9c1e345bb46bc5d47861b460": 2}


class ArtifactIntegrityError(ValueError):
    """A bundle manifest or model-file checksum does not match."""


class FeatureVersionError(ValueError):
    """The model was trained on another version of the features."""


class LocalArtifactStore:
    """Store bundles under ``base_dir`` and return ``file://`` manifest URIs.

    ``reject_git_worktree`` refuses a base directory that sits inside a
    repository checkout. Tests pass a temporary directory instead.
    """

    def __init__(self, base_dir: Path, *, reject_git_worktree: bool = True) -> None:
        self.base_dir = Path(base_dir).resolve()
        if reject_git_worktree and _inside_git_worktree(self.base_dir):
            raise ValueError(f"artifact base_dir is inside the git worktree: {self.base_dir}")
        self.base_dir.mkdir(parents=True, exist_ok=True)

    def write_files(self, key: str, files: Mapping[str, bytes]) -> str:
        """Write ``files`` under ``key`` and return the manifest URI."""
        root = self._bundle_dir(key)
        for rel, payload in files.items():
            path = _safe_child(root, rel)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(payload)
        return (root / "manifest.json").resolve().as_uri()

    def read_files(self, uri: str) -> dict[str, bytes]:
        """Read every file in the bundle named by a ``file://`` manifest URI."""
        manifest_path = _file_uri_to_path(uri)
        if manifest_path.name != "manifest.json":
            raise ValueError("artifact URI must point at manifest.json")
        root = manifest_path.parent.resolve()
        if not _is_relative_to(root, self.base_dir):
            raise ValueError("artifact URI is outside the store")
        files: dict[str, bytes] = {}
        for path in root.rglob("*"):
            if path.is_file():
                files[path.relative_to(root).as_posix()] = path.read_bytes()
        return files

    def _bundle_dir(self, key: str) -> Path:
        if not key or key.startswith(("/", "\\")) or ".." in Path(key).parts:
            raise ValueError(f"artifact key must be a relative path, not {key}")
        root = _safe_child(self.base_dir, key)
        root.mkdir(parents=True, exist_ok=True)
        return root


class S3ArtifactStore:
    """Store write-once bundles with an injected client that implements put and get.

    The client is called as ``put_object(Bucket, Key, Body, IfNoneMatch)`` and
    ``get_object(Bucket, Key)``. ``get_object`` returns a mapping whose
    ``Body`` has ``read()``. Tests pass a fake client, so no live account
    is required. URIs look like ``s3://bucket/prefix/key/manifest.json``.
    """

    def __init__(self, client: object, bucket: str, prefix: str = "") -> None:
        self.client = client
        self.bucket = bucket
        self.prefix = prefix.strip("/")

    def write_files(self, key: str, files: Mapping[str, bytes]) -> str:
        """Upload ``files`` and return the manifest URI."""
        base = "/".join(part for part in (self.prefix, key.strip("/")) if part)
        for rel, payload in files.items():
            self._add(f"{base}/{rel}", payload)
        return f"s3://{self.bucket}/{base}/manifest.json"

    def _add(self, key: str, payload: bytes) -> None:
        """Write a new object. A stored one may belong to a live model, so it stays."""
        try:
            self.client.put_object(  # type: ignore[attr-defined]
                Bucket=self.bucket, Key=key, Body=payload, IfNoneMatch="*"
            )
        except Exception as exc:
            if not _is_taken(exc):
                raise
            if self._get(self.bucket, key) != payload:
                raise FileExistsError(
                    f"s3://{self.bucket}/{key} already holds another model. "
                    "Train under a new experiment id."
                ) from exc

    def read_files(self, uri: str) -> dict[str, bytes]:
        """Download the manifest, then every file named in its checksums."""
        bucket, object_key = _parse_s3_uri(uri)
        manifest_bytes = self._get(bucket, object_key)
        manifest = json.loads(manifest_bytes)
        files = {"manifest.json": manifest_bytes}
        prefix = object_key.rsplit("/", 1)[0]
        for rel in manifest["checksums"]:
            files[rel] = self._get(bucket, f"{prefix}/{rel}")
        return files

    def _get(self, bucket: str, key: str) -> bytes:
        response = self.client.get_object(Bucket=bucket, Key=key)  # type: ignore[attr-defined]
        body = response["Body"]
        return body.read()


def save_bundle(store, key: str, model_files: Mapping[str, bytes], manifest_body: Mapping) -> str:
    """Attach checksums and write ``manifest.json`` plus the model files."""
    checksums = {rel: hashlib.sha256(payload).hexdigest() for rel, payload in model_files.items()}
    entries = []
    for entry in manifest_body["snapshot_models"]:
        path = entry["path"]
        updated = dict(entry)
        updated["sha256"] = checksums[path]
        entries.append(updated)
    manifest = dict(manifest_body)
    manifest["schema_version"] = 1
    manifest["feature_version"] = FEATURE_VERSION
    manifest["snapshot_models"] = entries
    manifest["checksums"] = checksums
    encoded = json.dumps(manifest, indent=2, sort_keys=True).encode()
    files = dict(model_files)
    files["manifest.json"] = encoded
    return store.write_files(key, files)


def load_bundle(store, uri: str) -> tuple[dict, dict[str, bytes]]:
    """Return the manifest and file bytes after version, checksum, and hash checks."""
    files = dict(store.read_files(uri))
    try:
        manifest = json.loads(files["manifest.json"])
    except (KeyError, json.JSONDecodeError) as exc:
        raise ArtifactIntegrityError("manifest.json is missing or not valid JSON") from exc
    missing = [name for name in _REQUIRED if name not in manifest]
    if missing:
        raise ArtifactIntegrityError("manifest is missing " + ", ".join(missing))
    if manifest["schema_version"] != 1:
        raise ArtifactIntegrityError("manifest schema_version is not 1")
    _require_current_features(manifest)
    checksums = manifest["checksums"]
    listed = {entry["path"]: entry["sha256"] for entry in manifest["snapshot_models"]}
    if set(listed) != set(checksums):
        raise ArtifactIntegrityError("checksum mismatch between snapshot_models and checksums")
    for rel, digest in checksums.items():
        payload = files.get(rel)
        actual = None if payload is None else hashlib.sha256(payload).hexdigest()
        if payload is None or actual != digest or listed[rel] != digest:
            raise ArtifactIntegrityError(f"checksum mismatch for {rel}")
    from models.matrix import feature_hash

    names = manifest["feature_names"]
    if feature_hash(names) != manifest["feature_hash"]:
        raise ArtifactIntegrityError("feature_hash does not match feature_names")
    return manifest, files


def _require_current_features(manifest: Mapping) -> None:
    trained_on = manifest.get("feature_version")
    if trained_on is None:
        trained_on = _UNSTAMPED_VERSIONS.get(manifest["code_sha"], 1)
    if trained_on != FEATURE_VERSION:
        raise FeatureVersionError(
            f"{manifest['version']} was trained on feature version {trained_on}, "
            f"but this code builds version {FEATURE_VERSION}"
        )


def _inside_git_worktree(path: Path) -> bool:
    current = path
    for parent in (current, *current.parents):
        if (parent / ".git").exists():
            try:
                path.resolve().relative_to(parent.resolve())
            except ValueError:
                return False
            return True
    return False


def _safe_child(root: Path, relative: str) -> Path:
    if not relative or ".." in Path(relative).parts or Path(relative).is_absolute():
        raise ValueError(f"bundle path must stay inside the store, not {relative}")
    child = (root / relative).resolve()
    if not _is_relative_to(child, root.resolve()):
        raise ValueError(f"bundle path must stay inside the store, not {relative}")
    return child


def _is_relative_to(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def _file_uri_to_path(uri: str) -> Path:
    parsed = urlparse(uri)
    if parsed.scheme != "file":
        raise ValueError(f"not a file URI: {uri}")
    return Path(url2pathname(unquote(parsed.path)))


def _is_taken(exc: Exception) -> bool:
    """Tell whether S3 refused ``If-None-Match: *`` because the key exists."""
    response = getattr(exc, "response", {})
    return response.get("ResponseMetadata", {}).get("HTTPStatusCode") == 412


def _parse_s3_uri(uri: str) -> tuple[str, str]:
    parsed = urlparse(uri)
    if parsed.scheme != "s3" or not parsed.netloc or not parsed.path:
        raise ValueError(f"not an s3 URI: {uri}")
    return parsed.netloc, parsed.path.lstrip("/")
