"""Build the public prediction JSON and put it in the public-data bucket."""

from __future__ import annotations

import tempfile
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

from publish.publish import publish_predictions

_WRITE_ONCE_PREFIX = "data/v1/public/games/"


def publish_to_bucket(conn: Any, s3: Any, bucket: str, *, now: datetime) -> int:
    """Publish the active predictions and return how many files were uploaded."""
    with tempfile.TemporaryDirectory(prefix="sports-lab-publish-") as raw:
        root = Path(raw)
        try:
            publish_predictions(conn, root, now=now)
        except ValueError as exc:
            if "no active prediction" not in str(exc):
                raise
            print(f"publish predictions skipped: {exc}")
            return 0
        return upload_tree(s3, bucket, root)


def upload_tree(s3: Any, bucket: str, root: Path) -> int:
    """Put every published file at the same relative key, including ``data/v1``.

    Objects under ``data/v1/public/games/`` are write-once. CloudFront caches
    that prefix as immutable, so a later run must not replace bytes already
    stored at those keys. ``IfNoneMatch='*'`` makes S3 reject the overwrite;
    ``PreconditionFailed`` is a safe skip. Mutable keys still update in place.
    """
    uploaded = 0
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        key = path.relative_to(root).as_posix()
        put_kwargs: dict[str, Any] = {
            "Bucket": bucket,
            "Key": key,
            "Body": path.read_bytes(),
            "ContentType": "application/json",
        }
        write_once = key.startswith(_WRITE_ONCE_PREFIX)
        if write_once:
            put_kwargs["IfNoneMatch"] = "*"
        try:
            s3.put_object(**put_kwargs)
        except Exception as exc:
            if write_once and _http_status(exc) == 412:
                continue
            raise
        uploaded += 1
    return uploaded


def _http_status(exc: BaseException) -> int | None:
    """Return the HTTP status of an S3 client error, or ``None`` for other errors."""
    response = getattr(exc, "response", None)
    metadata = response.get("ResponseMetadata") if isinstance(response, Mapping) else None
    return metadata.get("HTTPStatusCode") if isinstance(metadata, Mapping) else None
