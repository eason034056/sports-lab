"""Build the public prediction JSON and put it in the public-data bucket.

Pre-game tasks can overlap, and the one that read the database first can
finish last. Each file therefore carries the time its rows were read, and a
put never replaces a file with a later read time.
"""

from __future__ import annotations

import hashlib
import tempfile
from collections import Counter
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

from publish.build import NoActivePredictionError
from publish.publish import publish_predictions

_WRITE_ONCE_PREFIX = "data/v1/public/games/"
_READ_AT = "read-at"
_ATTEMPTS = 5


class Outcome(StrEnum):
    """What happened to one file."""

    UPLOADED = "uploaded"
    UNCHANGED = "unchanged"
    STALE = "stale"


@dataclass(frozen=True)
class _Stored:
    """The copy of a file that is already in the bucket."""

    etag: str
    read_at: datetime | None

    def holds(self, body: bytes) -> bool:
        """True when the content is ``body``. The bucket's SSE-S3 etags are MD5 digests."""
        return self.etag.strip('"') == hashlib.md5(body, usedforsecurity=False).hexdigest()


def publish_to_bucket(
    conn: Any,
    s3: Any,
    bucket: str,
    *,
    now: datetime,
    game_ids: Collection[int] | None = None,
) -> None:
    """Publish the active predictions and log how many files each outcome has.

    ``game_ids`` limits the publish to the dates of those games and the home
    page. Every file on those dates is compared with the bucket, so a file an
    earlier publish failed to upload is repaired.
    """
    with tempfile.TemporaryDirectory(prefix="sports-lab-publish-") as raw:
        root = Path(raw)
        try:
            publication = publish_predictions(conn, root, now=now, game_ids=game_ids)
        except NoActivePredictionError as exc:
            print(f"publish predictions skipped: {exc}")
            return
        counts = Counter(
            _put(
                s3,
                bucket,
                path.relative_to(root).as_posix(),
                path.read_bytes(),
                publication.read_at,
            )
            for path in sorted(root.rglob("*"))
            if path.is_file()
        )
    print("publish " + " ".join(f"{outcome}={counts[outcome]}" for outcome in Outcome))


def _put(s3: Any, bucket: str, key: str, body: bytes, read_at: datetime) -> Outcome:
    """Put ``body`` unless the bucket already has it, or has a newer copy.

    CloudFront caches ``_WRITE_ONCE_PREFIX`` as immutable, so a file there is
    never replaced. The put is conditional on the copy just checked. When
    another task changes the file in between, S3 refuses and the check repeats.
    """
    for _ in range(_ATTEMPTS):
        stored = _stored(s3, bucket, key)
        if stored is None:
            condition = {"IfNoneMatch": "*"}
        elif key.startswith(_WRITE_ONCE_PREFIX) or stored.holds(body):
            return Outcome.UNCHANGED
        elif stored.read_at is not None and stored.read_at > read_at:
            return Outcome.STALE
        else:
            condition = {"IfMatch": stored.etag}
        try:
            s3.put_object(
                Bucket=bucket,
                Key=key,
                Body=body,
                ContentType="application/json",
                Metadata={_READ_AT: read_at.isoformat()},
                **condition,
            )
        except Exception as exc:
            if _http_status(exc) not in {409, 412}:
                raise
        else:
            return Outcome.UPLOADED
    raise RuntimeError(f"{key} changed during each of {_ATTEMPTS} upload attempts")


def _stored(s3: Any, bucket: str, key: str) -> _Stored | None:
    try:
        head = s3.head_object(Bucket=bucket, Key=key)
    except Exception as exc:
        if _http_status(exc) != 404:
            raise
        return None
    read_at = head["Metadata"].get(_READ_AT)
    return _Stored(head["ETag"], None if read_at is None else datetime.fromisoformat(read_at))


def _http_status(exc: BaseException) -> int | None:
    """Return the HTTP status of an S3 client error, or ``None`` for other errors."""
    response = getattr(exc, "response", None)
    metadata = response.get("ResponseMetadata") if isinstance(response, Mapping) else None
    return metadata.get("HTTPStatusCode") if isinstance(metadata, Mapping) else None
