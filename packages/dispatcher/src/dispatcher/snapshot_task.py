"""Fargate entrypoint for one claimed snapshot batch.

The dispatcher starts this command with ``SNAPSHOT_BATCH`` set and does not
replace the command. Each item is one ``(game_id, tip_utc, point)`` that
the dispatcher already claimed. An empty or unpublished prop board is a
completed point. One game's fetch or write error is recorded as ``failed``
and the rest of the batch still runs. After at least one claimed point
completes, the task refreshes the latest NBA injury PDF, scores those
points with the live model when one is promoted, and publishes public JSON.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote_plus

from ingest.bdl_client import BdlClient, BdlError, resolve_api_key

from dispatcher.claims import claim_object_status, transition_claim
from dispatcher.live_lines import SnapshotJob, record_snapshot
from dispatcher.plan import DuePoint
from dispatcher.points import SNAPSHOT_POINTS, parse_utc
from dispatcher.rds_sync import ClaimSync, sync_claims

RDS_SECRET_ID = "sports-lab/rds/credentials"


class _MissedDuringWrite(Exception):
    """The claim became missed while the database transaction was open."""


class _CompletedDuringWrite(Exception):
    """Another writer finished this claim, so this task must not replace its rows."""


class _UnverifiedClaim(Exception):
    """The claim status could not be read, so the database transaction must roll back."""


@dataclass(frozen=True)
class SnapshotOutcome:
    """What one claimed point did.

    ``status`` is ``completed``, ``failed``, or ``missed``. ``missed`` means
    the claim was already terminal, so this run stored nothing.
    """

    game_id: int
    point: str
    status: str
    observations: int
    medians: int
    error: str = ""


def parse_snapshot_batch(payload: object) -> tuple[SnapshotJob, ...]:
    """Read the ``SNAPSHOT_BATCH`` object the dispatcher puts on the container."""
    if not isinstance(payload, Mapping):
        raise ValueError("SNAPSHOT_BATCH must be an object")
    items = payload.get("items")
    if not isinstance(items, list):
        raise ValueError("SNAPSHOT_BATCH items must be a list")
    jobs: list[SnapshotJob] = []
    for item in items:
        if not isinstance(item, Mapping):
            raise ValueError("SNAPSHOT_BATCH item must be an object")
        point = item.get("point")
        if point not in SNAPSHOT_POINTS:
            raise ValueError(f"unknown snapshot point {point}")
        game_id = item.get("game_id")
        if type(game_id) is not int:
            raise ValueError("game_id must be an integer")
        tip_utc = parse_utc(item.get("tip_utc")) if isinstance(item.get("tip_utc"), str) else None
        target_at = (
            parse_utc(item.get("target_at")) if isinstance(item.get("target_at"), str) else None
        )
        if tip_utc is None or target_at is None:
            raise ValueError("tip_utc and target_at are required")
        claim_key = item.get("claim_key")
        if not isinstance(claim_key, str) or not claim_key.strip():
            raise ValueError("claim_key is required")
        jobs.append(
            SnapshotJob(
                game_id=game_id,
                tip_utc=tip_utc,
                point=str(point),
                claim_key=claim_key,
                target_at=target_at,
            )
        )
    return tuple(jobs)


def run_claimed_snapshots(
    conn: Any,
    client: Any,
    jobs: Sequence[SnapshotJob],
    *,
    now: datetime,
    s3: Any = None,
    bucket: str = "",
) -> tuple[SnapshotOutcome, ...]:
    """Fetch props for each claimed point and store the ladder and the median.

    ``client`` must provide ``player_props(game_id)``. Each claim moves from
    ``claimed`` to ``running`` before the fetch. The status learned from that
    read is kept: a claim already ``missed`` or ``completed`` is not fetched
    and writes nothing. A ``missed`` or ``completed`` claim discovered during
    the database write rolls that transaction back. A ``BdlError`` or a write error on one
    game does not stop the next game. Any other fetch error marks the claim
    ``failed`` and is raised again.
    """
    outcomes: list[SnapshotOutcome] = []
    for job in jobs:
        prepared = _prepare_claim(s3, bucket, job, now)
        if prepared == "missed":
            outcomes.append(_missed(job))
            continue
        if prepared == "completed":
            outcomes.append(_already_completed(job))
            continue
        if prepared == "unverified":
            outcomes.append(_unverified(job))
            continue
        try:
            payload = client.player_props(job.game_id)
        except BdlError as exc:
            outcomes.append(_after_fetch_error(conn, job, now, s3, bucket, exc))
            continue
        except Exception:
            _mark_failed_best_effort(s3, bucket, job, now)
            raise
        seen = _status_after_fetch(s3, bucket, job)
        if seen == "missed":
            outcomes.append(_missed(job))
            continue
        if seen == "completed":
            outcomes.append(_already_completed(job))
            continue
        if seen == "unverified":
            outcomes.append(_unverified(job))
            continue
        try:
            with conn.transaction():
                result = record_snapshot(conn, job, payload, now=now)
                _sync(conn, job, "completed", now)
                _settle_before_commit(s3, bucket, job, now)
        except _MissedDuringWrite:
            outcomes.append(_missed(job))
            continue
        except _CompletedDuringWrite:
            outcomes.append(_already_completed(job))
            continue
        except _UnverifiedClaim as exc:
            outcomes.append(_unverified(job, str(exc)))
            continue
        except Exception as exc:
            outcomes.append(_after_fetch_error(conn, job, now, s3, bucket, exc))
            continue
        outcomes.append(
            SnapshotOutcome(
                game_id=job.game_id,
                point=job.point,
                status="completed",
                observations=result.observations,
                medians=result.medians,
            )
        )
    return tuple(outcomes)


def run_from_environment(
    env: Mapping[str, str],
    *,
    client: Any = None,
    conn: Any = None,
    s3: Any = None,
    secrets_client: Any = None,
    now: datetime | None = None,
) -> int:
    """Run the batch in ``SNAPSHOT_BATCH``. Return 2 when the batch is unusable.

    Return 1 when any point failed and 0 when every point completed or was
    already missed. Database and API clients are opened only after the batch
    parses.
    """
    raw = env.get("SNAPSHOT_BATCH", "").strip()
    if not raw:
        print("SNAPSHOT_BATCH is required", file=sys.stderr)
        return 2
    try:
        jobs = parse_snapshot_batch(json.loads(raw))
    except (json.JSONDecodeError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    opened_conn = None
    opened_client = None
    try:
        if conn is None:
            opened_conn = connect(env, secrets_client=secrets_client)
            conn = opened_conn
        if client is None:
            opened_client = BdlClient(resolve_api_key(env, secrets_client=secrets_client))
            client = opened_client
        bucket = env.get("SCHEDULE_BUCKET", "").strip()
        models_bucket = env.get("MODELS_BUCKET", "").strip()
        public_bucket = env.get("PUBLIC_DATA_BUCKET", "").strip()
        if s3 is None and (bucket or models_bucket or public_bucket):
            s3 = _s3_client()
        clock = now or datetime.now(UTC)
        outcomes = run_claimed_snapshots(
            conn,
            client,
            jobs,
            now=clock,
            s3=s3,
            bucket=bucket,
        )
        if any(item.status == "completed" for item in outcomes):
            from dispatcher.pregame import run_pregame_steps

            run_pregame_steps(conn, env, outcomes, now=clock, s3=s3)
    finally:
        if opened_client is not None:
            opened_client.close()
        if opened_conn is not None:
            opened_conn.close()
    for item in outcomes:
        print(f"{item.game_id} {item.point} {item.status} observations={item.observations}")
        if item.error:
            print(item.error, file=sys.stderr)
    if any(item.status == "failed" for item in outcomes):
        return 1
    return 0


def main() -> int:
    """Process entry. The task definition command is ``python -m dispatcher.snapshot_task``."""
    import os

    return run_from_environment(os.environ)


def connect(env: Mapping[str, str], *, secrets_client: Any = None) -> Any:
    """Open Postgres from ``DATABASE_URL`` / ``PG*``, or from the RDS secret."""
    if env.get("DATABASE_URL", "").strip() or env.get("PGUSER", "").strip():
        from ingest.cli import connect_from_env

        return connect_from_env(env)
    secret_id = env.get("RDS_SECRET_ID", "").strip() or RDS_SECRET_ID
    return _connect_secret(secret_id, secrets_client=secrets_client)


def _connect_secret(secret_id: str, *, secrets_client: Any) -> Any:
    import psycopg
    from psycopg.rows import dict_row

    client = secrets_client if secrets_client is not None else _secrets_client()
    try:
        response = client.get_secret_value(SecretId=secret_id)
    except Exception:
        raise RuntimeError("could not read the database secret") from None
    raw = response.get("SecretString") if isinstance(response, dict) else None
    if not isinstance(raw, str):
        raise RuntimeError("database secret is empty")
    url = _database_url(raw)
    return psycopg.connect(url, row_factory=dict_row)


def _database_url(raw: str) -> str:
    """Build a libpq URL from the RDS secret JSON. The URL is not logged."""
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        raise RuntimeError("database secret was not JSON") from None
    if not isinstance(data, dict):
        raise RuntimeError("database secret was not an object")
    user = data.get("username")
    password = data.get("password")
    host = data.get("host")
    name = data.get("dbname") or data.get("database")
    port = data.get("port", 5432)
    if not all(isinstance(item, str) and item.strip() for item in (user, password, host, name)):
        raise RuntimeError("database secret is missing connection fields")
    if isinstance(port, str) and port.isdigit():
        port = int(port)
    if type(port) is not int:
        raise RuntimeError("database secret port is invalid")
    return (
        "postgresql://"
        + quote_plus(user)
        + ":"
        + quote_plus(password)
        + "@"
        + host
        + ":"
        + str(port)
        + "/"
        + quote_plus(name)
    )


def _prepare_claim(s3: Any, bucket: str, job: SnapshotJob, now: datetime) -> str | None:
    """Move a live claim to ``running`` and return the status that one read saw.

    ``None`` means this run is not tracking a bucket. ``unverified`` means the
    read failed, so the caller must not write the database. A terminal status
    is returned without a second read and without changing the object. A put
    error on an object that is still ``claimed`` returns ``claimed``.
    """
    if s3 is None or not bucket:
        return None
    try:
        observed = transition_claim(s3, bucket, _due_point(job), "running", now)
    except Exception as exc:
        print(f"claim read failed for {job.claim_key}: {exc}", file=sys.stderr)
        return "unverified"
    return observed.status


def _status_after_fetch(s3: Any, bucket: str, job: SnapshotJob) -> str | None:
    """Re-read after the fetch. A read error is ``unverified``, not "still open"."""
    if s3 is None or not bucket:
        return None
    try:
        return claim_object_status(s3, bucket, _due_point(job))
    except Exception as exc:
        print(f"claim read failed for {job.claim_key}: {exc}", file=sys.stderr)
        return "unverified"


def _settle_before_commit(s3: Any, bucket: str, job: SnapshotJob, now: datetime) -> None:
    """Finish the S3 claim before the database transaction commits.

    Only a landed ``completed`` write commits. A claim already observed as
    ``missed`` or ``completed`` rolls back without another read. A write that
    does not land is read again: ``missed`` and ``completed`` roll back, and
    any other status or a failed re-read rolls back as unverified.
    """
    if s3 is None or not bucket:
        return
    try:
        settled = transition_claim(s3, bucket, _due_point(job), "completed", now)
    except Exception as exc:
        raise _UnverifiedClaim(str(exc)) from exc
    if settled.wrote:
        return
    if settled.status == "missed":
        raise _MissedDuringWrite()
    if settled.status == "completed":
        raise _CompletedDuringWrite()
    live = _live_claim_status(s3, bucket, job)
    if live == "missed":
        raise _MissedDuringWrite()
    if live == "completed":
        raise _CompletedDuringWrite()
    raise _UnverifiedClaim(live or "claim status unread")


def _live_claim_status(s3: Any, bucket: str, job: SnapshotJob) -> str | None:
    """Return the status stored now, or None when that read fails."""
    try:
        return claim_object_status(s3, bucket, _due_point(job))
    except Exception as exc:
        print(f"claim read failed for {job.claim_key}: {exc}", file=sys.stderr)
        return None


def _after_fetch_error(
    conn: Any,
    job: SnapshotJob,
    now: datetime,
    s3: Any,
    bucket: str,
    exc: BaseException,
) -> SnapshotOutcome:
    """Record a fetch or write failure unless the claim is already terminal."""
    seen = _status_after_fetch(s3, bucket, job)
    if seen == "missed":
        return _missed(job)
    if seen == "completed":
        return _already_completed(job)
    if seen == "unverified":
        return _unverified(job, str(exc))
    return _fail(conn, job, now, s3, bucket, str(exc))


def _fail(
    conn: Any,
    job: SnapshotJob,
    now: datetime,
    s3: Any,
    bucket: str,
    message: str,
) -> SnapshotOutcome:
    try:
        with conn.transaction():
            _sync(conn, job, "failed", now)
    except Exception as exc:
        message = f"{message}; snapshot_runs update failed: {exc}"
    _mark_failed_best_effort(s3, bucket, job, now)
    return SnapshotOutcome(
        game_id=job.game_id,
        point=job.point,
        status="failed",
        observations=0,
        medians=0,
        error=message,
    )


def _sync(conn: Any, job: SnapshotJob, status: str, now: datetime) -> None:
    sync_claims(
        conn,
        [
            ClaimSync(
                game_id=job.game_id,
                snapshot_point=job.point,
                tip_utc=job.tip_utc,
                status=status,
                claimed_at=now,
                claim_key=job.claim_key,
            )
        ],
    )


def _due_point(job: SnapshotJob) -> DuePoint:
    return DuePoint(
        game_id=job.game_id,
        tip_utc=job.tip_utc,
        point=job.point,
        target_at=job.target_at,
    )


def _missed(job: SnapshotJob) -> SnapshotOutcome:
    """A late task found ``missed`` and stored no rows for this point."""
    return SnapshotOutcome(
        game_id=job.game_id,
        point=job.point,
        status="missed",
        observations=0,
        medians=0,
        error="claim already missed",
    )


def _already_completed(job: SnapshotJob) -> SnapshotOutcome:
    """The claim was already completed, so this run does not downgrade it."""
    return SnapshotOutcome(
        game_id=job.game_id,
        point=job.point,
        status="completed",
        observations=0,
        medians=0,
    )


def _unverified(job: SnapshotJob, message: str = "claim status unread") -> SnapshotOutcome:
    """The claim could not be read, so nothing was committed."""
    return SnapshotOutcome(
        game_id=job.game_id,
        point=job.point,
        status="failed",
        observations=0,
        medians=0,
        error=message,
    )


def _mark_failed_best_effort(s3: Any, bucket: str, job: SnapshotJob, now: datetime) -> None:
    """Leave ``running`` when the put works. A put error does not raise."""
    if s3 is None or not bucket:
        return
    try:
        transition_claim(s3, bucket, _due_point(job), "failed", now)
    except Exception as exc:
        print(f"claim update failed for {job.claim_key}: {exc}", file=sys.stderr)


def _s3_client() -> Any:
    import boto3

    return boto3.client("s3")


def _secrets_client() -> Any:
    import boto3

    return boto3.client("secretsmanager")


if __name__ == "__main__":
    raise SystemExit(main())
