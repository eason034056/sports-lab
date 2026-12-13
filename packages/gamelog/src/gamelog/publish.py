"""Write the thirty team files, then swap the manifest.

Local publishes write every club into ``<output>/v/<version>/`` first. The
manifest is written to a temporary file in ``<output>`` and installed with
``os.replace``, which is atomic on the same filesystem. A team write that
raises leaves the previous ``manifest.json`` where it is.

S3 publishes put the thirty versioned objects first and the manifest object
last. A failed team upload raises before the manifest put. Team objects are
cached as immutable. The manifest is cached for 60 seconds, the same
short TTL the site uses for ``/data/v1/public/latest``.

``output`` must sit outside the git checkout. The guard runs before any
directory is created.
"""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Mapping
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from gamelog.build import TeamLog, to_document
from gamelog.paths import PublishPathError, ensure_outside_repository, path_inside_repository
from gamelog.schema import validate_publication
from gamelog.teams import NBA_TEAMS

TEAM_CACHE_CONTROL = "public, max-age=31536000, immutable"
MANIFEST_CACHE_CONTROL = "public, max-age=60"
CONTENT_TYPE = "application/json"


def dumps(payload: Mapping[str, Any]) -> str:
    """Serialize with stable key order and a trailing newline.

    ``allow_nan`` is off so a bad stat cannot become the token ``NaN``,
    which is not JSON. Keys stay in the order the document was built.
    """
    return json.dumps(payload, indent=2, allow_nan=False, ensure_ascii=False) + "\n"


def build_manifest(version: str, through: str) -> dict[str, Any]:
    """Return the pointer that names ``version`` and the thirty relative paths.

    Paths are relative to the manifest, ``v/<version>/<team>.json``, so the
    same document works for a local directory and for an S3 prefix.
    """
    return {
        "version": version,
        "through": through,
        "teams": list(NBA_TEAMS),
        "files": {team: f"v/{version}/{team}.json" for team in NBA_TEAMS},
    }


def default_version(through: date, now: datetime) -> str:
    """Build a version that changes on every clock reading.

    The stamp is UTC so two publishes of the same ``through`` date keep both
    version directories. Pass ``--version`` when the name must be fixed.
    """
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    stamp = now.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    return f"{through.isoformat()}-{stamp}"


def documents_from(logs: Mapping[str, TeamLog]) -> dict[str, dict[str, Any]]:
    """Convert all thirty logs into JSON documents, in ``NBA_TEAMS`` order."""
    return {team: to_document(logs[team]) for team in NBA_TEAMS}


class LocalDirectoryTarget:
    """Write team files under ``v/<version>`` and then swap ``manifest.json``."""

    def __init__(self, output_dir: Path) -> None:
        self.output_dir = Path(output_dir)

    def publish(
        self,
        version: str,
        documents: Mapping[str, Mapping[str, Any]],
        manifest: Mapping[str, Any],
    ) -> None:
        """Validate, write the thirty files, then replace the manifest.

        Validation runs first. An invalid document does not create the
        version directory and does not touch an existing manifest.
        """
        validate_publication(documents, manifest)
        root = ensure_outside_repository(self.output_dir)
        version_dir = root / "v" / version
        if path_inside_repository(version_dir):
            raise PublishPathError(f"refusing to write inside the git repository: {version_dir}")
        version_dir.mkdir(parents=True, exist_ok=True)
        for team in NBA_TEAMS:
            self.write_team(version_dir / f"{team}.json", dumps(documents[team]))
        self.write_manifest(root / "manifest.json", dumps(manifest))

    def write_team(self, path: Path, text: str) -> None:
        """Install one team file by replacing a temp file in the same directory."""
        _atomic_write(path, text)

    def write_manifest(self, path: Path, text: str) -> None:
        """Install the manifest last. ``os.replace`` is the atomic swap."""
        _atomic_write(path, text)


class S3Target:
    """Upload the versioned team objects, then the manifest object."""

    def __init__(self, client: Any, bucket: str, prefix: str = "gamelog") -> None:
        self.client = client
        self.bucket = bucket
        self.prefix = clean_prefix(prefix)

    def publish(
        self,
        version: str,
        documents: Mapping[str, Mapping[str, Any]],
        manifest: Mapping[str, Any],
    ) -> None:
        """Put thirty team keys, then ``manifest.json``.

        ``put_object`` errors propagate. The manifest is not uploaded when
        any team upload raises.
        """
        validate_publication(documents, manifest)
        for team in NBA_TEAMS:
            key = self.key(f"v/{version}/{team}.json")
            self.put(key, dumps(documents[team]), TEAM_CACHE_CONTROL)
        self.put(self.key("manifest.json"), dumps(manifest), MANIFEST_CACHE_CONTROL)

    def key(self, relative: str) -> str:
        """Prefix a path that is relative to the manifest."""
        if self.prefix:
            return f"{self.prefix}/{relative}"
        return relative

    def put(self, key: str, body: str, cache_control: str) -> None:
        """Put one JSON object with an explicit content type and cache policy."""
        self.client.put_object(
            Bucket=self.bucket,
            Key=key,
            Body=body.encode("utf-8"),
            ContentType=CONTENT_TYPE,
            CacheControl=cache_control,
        )


def clean_prefix(prefix: str) -> str:
    """Strip slashes and reject empty segments, ``.``, and ``..``."""
    cleaned = prefix.strip("/")
    if cleaned == "":
        return ""
    parts = cleaned.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise PublishPathError(f"s3 prefix is not a safe path: {prefix}")
    return "/".join(parts)


def _atomic_write(path: Path, text: str) -> None:
    """Write ``text`` to a sibling temp file and ``os.replace`` it onto ``path``."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".gamelog-", suffix=".tmp", dir=path.parent)
    temp_path = Path(temporary)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, path)
    except Exception:
        temp_path.unlink(missing_ok=True)
        raise
