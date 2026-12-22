"""Conditional S3 claims for one snapshot point.

A new object is created with ``If-None-Match: *``. An existing object is
replaced only with ``If-Match`` of the etag just read, and only when the
point may be reclaimed: status ``failed``, or status ``claimed`` or
``running`` with ``claimed_at`` more than 8 minutes ago, and only while
``now < tip``. A fresh ``running`` claim stays held so a live fetch is not
taken over.
HTTP 412 ``PreconditionFailed`` and HTTP 409 ``ConditionalRequestConflict``
are both a lost conditional-write race.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from dispatcher.plan import DuePoint
from dispatcher.points import format_utc, parse_utc

STALE_AFTER = timedelta(minutes=8)


@dataclass(frozen=True)
class StoredClaim:
    """The status, clock, and etag of a claim object that is already in the bucket."""

    status: str
    claimed_at: datetime | None
    etag: str


@dataclass(frozen=True)
class AcquiredClaim:
    """A point this tick won, plus the etag needed to mark it failed."""

    point: DuePoint
    key: str
    etag: str


def claim_key(game_id: int, tip_utc: datetime, point: str) -> str:
    """Return ``claims/{game_id}/{tip_utc}/{point}`` using the UTC ISO tip."""
    return f"claims/{game_id}/{format_utc(tip_utc)}/{point}"


def claim_is_reclaimable(
    status: str,
    claimed_at: datetime | None,
    now: datetime,
    tip: datetime,
) -> bool:
    """True when this tick may take over an existing claim and run the point.

    ``completed``, ``missed``, and ``superseded`` are never reclaimed.
    ``failed`` is reclaimable before tip. ``claimed`` and ``running`` are
    reclaimable only after ``claimed_at`` is older than 8 minutes. Equality
    with 8 minutes stays held. Nothing is reclaimable once ``now`` reaches tip.
    """
    if now >= tip:
        return False
    if status == "failed":
        return True
    if status not in {"claimed", "running"} or claimed_at is None or claimed_at.tzinfo is None:
        return False
    return now - claimed_at > STALE_AFTER


def claim_for_run(s3: Any, bucket: str, point: DuePoint, now: datetime) -> AcquiredClaim | None:
    """Create or reclaim the run point. Return None when this tick did not win it."""
    if now >= point.tip_utc:
        return None
    key = claim_key(point.game_id, point.tip_utc, point.point)
    document = _document("claimed", now, point)
    try:
        etag = _put(s3, bucket, key, document, etag=None)
    except Exception as exc:
        if not _is_precondition_failed(exc):
            raise
    else:
        return AcquiredClaim(point=point, key=key, etag=etag)
    existing = _read(s3, bucket, key)
    if not claim_is_reclaimable(existing.status, existing.claimed_at, now, point.tip_utc):
        return None
    try:
        etag = _put(s3, bucket, key, document, etag=existing.etag)
    except Exception as exc:
        if not _is_precondition_failed(exc):
            raise
        return None
    return AcquiredClaim(point=point, key=key, etag=etag)


def record_missed(s3: Any, bucket: str, point: DuePoint, now: datetime) -> bool:
    """Write ``missed`` for an earlier due point. Never turns that point into a run.

    A missing object is created. ``failed``, and ``claimed`` or ``running``
    older than 8 minutes, are overwritten so a late or stranded point is not
    started on a later tick. ``completed``, fresh ``claimed``, fresh
    ``running``, ``missed``, and ``superseded`` are left in place. Returns
    True when the object is missed afterwards.
    """
    if now >= point.tip_utc:
        return False
    key = claim_key(point.game_id, point.tip_utc, point.point)
    document = _document("missed", now, point)
    try:
        _put(s3, bucket, key, document, etag=None)
    except Exception as exc:
        if not _is_precondition_failed(exc):
            raise
    else:
        return True
    existing = _read(s3, bucket, key)
    if existing.status == "missed":
        return True
    if not _should_overwrite_with_missed(existing, now):
        return False
    try:
        _put(s3, bucket, key, document, etag=existing.etag)
    except Exception as exc:
        if not _is_precondition_failed(exc):
            raise
        return False
    return True


@dataclass(frozen=True)
class ClaimTransition:
    """What one read of a claim established, with no follow-up read.

    ``status`` is the status that read already saw when the write did not
    land, or the requested status when the write landed. ``wrote`` is False
    for a terminal object, a lost race, or a put that raised after the read.
    """

    status: str | None
    wrote: bool


def record_claim_status(
    s3: Any,
    bucket: str,
    point: DuePoint,
    status: str,
    now: datetime,
) -> bool:
    """Write ``running``, ``completed``, or ``failed`` onto the claim for this point.

    The snapshot task calls this before the fetch (``running``) and again
    before commit (``completed`` or ``failed``). A missing object is created.
    ``missed`` and ``completed`` are terminal: the object is left unchanged
    and this returns False. A lost race or a put error after a successful
    read also returns False and does not raise.
    """
    return transition_claim(s3, bucket, point, status, now).wrote


def transition_claim(
    s3: Any,
    bucket: str,
    point: DuePoint,
    status: str,
    now: datetime,
) -> ClaimTransition:
    """Read the claim once and write ``status`` unless it is already terminal.

    The returned ``status`` comes from that read, or from the write when the
    write lands. Callers that see ``missed`` or ``completed`` must not read
    the object again to discover the same fact.
    """
    if status not in {"running", "completed", "failed"}:
        raise ValueError(f"unsupported claim status {status}")
    key = claim_key(point.game_id, point.tip_utc, point.point)
    document = _document(status, now, point)
    try:
        existing = _read(s3, bucket, key)
    except Exception as exc:
        if not _is_missing(exc):
            raise
        try:
            _put(s3, bucket, key, document, etag=None)
        except Exception as create_error:
            if not _is_precondition_failed(create_error):
                raise
            return ClaimTransition(status=None, wrote=False)
        return ClaimTransition(status=status, wrote=True)
    if existing.status in {"missed", "completed"}:
        return ClaimTransition(status=existing.status, wrote=False)
    try:
        _put(s3, bucket, key, document, etag=existing.etag)
    except Exception:
        return ClaimTransition(status=existing.status, wrote=False)
    return ClaimTransition(status=status, wrote=True)


def claim_object_status(s3: Any, bucket: str, point: DuePoint) -> str | None:
    """Return the status stored for this point, or None when the object is absent."""
    key = claim_key(point.game_id, point.tip_utc, point.point)
    try:
        return _read(s3, bucket, key).status
    except Exception as exc:
        if _is_missing(exc):
            return None
        raise


def mark_failed(s3: Any, bucket: str, acquired: AcquiredClaim, now: datetime) -> None:
    """Set a claim this tick won to ``failed`` so a later tick can reclaim it."""
    document = _document("failed", now, acquired.point)
    try:
        _put(s3, bucket, acquired.key, document, etag=acquired.etag)
    except Exception as exc:
        if not _is_precondition_failed(exc):
            raise


def _should_overwrite_with_missed(existing: StoredClaim, now: datetime) -> bool:
    if existing.status == "failed":
        return True
    if existing.status not in {"claimed", "running"} or existing.claimed_at is None:
        return False
    if existing.claimed_at.tzinfo is None:
        return False
    return now - existing.claimed_at > STALE_AFTER


def _document(status: str, claimed_at: datetime, point: DuePoint) -> dict[str, object]:
    return {
        "status": status,
        "claimed_at": format_utc(claimed_at),
        "game_id": point.game_id,
        "tip_utc": format_utc(point.tip_utc),
        "point": point.point,
    }


def _put(s3: Any, bucket: str, key: str, document: dict[str, object], etag: str | None) -> str:
    kwargs: dict[str, object] = {
        "Bucket": bucket,
        "Key": key,
        "Body": json.dumps(document, sort_keys=True).encode("utf-8"),
        "ContentType": "application/json",
    }
    if etag is None:
        kwargs["IfNoneMatch"] = "*"
    else:
        kwargs["IfMatch"] = etag
    response = s3.put_object(**kwargs)
    written = response.get("ETag")
    if not isinstance(written, str) or not written:
        raise RuntimeError("conditional put did not return an etag")
    return written


def _read(s3: Any, bucket: str, key: str) -> StoredClaim:
    obj = s3.get_object(Bucket=bucket, Key=key)
    raw = obj["Body"].read()
    if not isinstance(raw, str):
        raw = raw.decode("utf-8")
    payload = json.loads(raw)
    status = payload.get("status") if isinstance(payload, dict) else None
    claimed_raw = payload.get("claimed_at") if isinstance(payload, dict) else None
    claimed_at = None
    if isinstance(claimed_raw, str):
        try:
            claimed_at = parse_utc(claimed_raw)
        except ValueError:
            claimed_at = None
    etag = obj.get("ETag")
    if not isinstance(status, str) or not isinstance(etag, str):
        raise RuntimeError(f"claim {key} is missing status or etag")
    return StoredClaim(status=status, claimed_at=claimed_at, etag=etag)


def _is_missing(exc: BaseException) -> bool:
    """True when the claim object is not in the bucket."""
    if isinstance(exc, KeyError):
        return True
    response = getattr(exc, "response", None)
    if not isinstance(response, dict):
        return False
    error = response.get("Error") or {}
    code = str(error.get("Code", "")) if isinstance(error, dict) else ""
    metadata = response.get("ResponseMetadata") or {}
    status = metadata.get("HTTPStatusCode") if isinstance(metadata, dict) else None
    return code in {"NoSuchKey", "NotFound", "404"} or status == 404


def _is_precondition_failed(exc: BaseException) -> bool:
    response = getattr(exc, "response", None)
    if not isinstance(response, dict):
        return False
    error = response.get("Error") or {}
    code = str(error.get("Code", "")) if isinstance(error, dict) else ""
    metadata = response.get("ResponseMetadata") or {}
    status = metadata.get("HTTPStatusCode") if isinstance(metadata, dict) else None
    return code in {"PreconditionFailed", "412", "ConditionalRequestConflict", "409"} or status in {
        412,
        409,
    }
