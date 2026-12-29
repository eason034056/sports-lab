"""One dispatcher tick: plan, claim, and start at most one Fargate task."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from dispatcher.claims import claim_for_run, mark_failed, record_missed
from dispatcher.fargate import run_snapshot_batch
from dispatcher.metrics import report_missed_points
from dispatcher.plan import DuePlan, DuePoint, plan_due
from dispatcher.schedule_doc import parse_schedule


@dataclass(frozen=True)
class DispatchResult:
    """What one tick claimed, what it newly recorded as missed, and whether a task started."""

    ran_task: bool
    claimed: tuple[DuePoint, ...]
    missed: tuple[DuePoint, ...]


def dispatch(
    *,
    s3: Any,
    ecs: Any,
    schedule: Mapping[str, Any],
    now: datetime,
    bucket: str,
    cluster: str,
    task_definition: str,
    subnets: Sequence[str],
    security_groups: Sequence[str],
    container_name: str = "snapshot",
    assign_public_ip: str = "ENABLED",
) -> DispatchResult:
    """Claim the latest due point per game and start one task for the winners.

    Earlier due points are stored as ``missed`` and are not part of the batch.
    They are reported before the task starts, so a failed start cannot hide them.
    When no point was newly claimed, ``RunTask`` is not called. When ``RunTask``
    raises, or the response places no task, each claim won in this tick is
    marked ``failed`` and the original error propagates. A failure while
    marking one claim does not skip the remaining claims.
    """
    plan = plan_due(parse_schedule(schedule), now)
    missed = _record_missed(s3, bucket, plan, now)
    if missed:
        report_missed_points(missed, now)
    acquired = []
    for point in plan.run:
        won = claim_for_run(s3, bucket, point, now)
        if won is not None:
            acquired.append(won)
    if not acquired:
        return DispatchResult(ran_task=False, claimed=(), missed=tuple(missed))
    try:
        run_snapshot_batch(
            ecs,
            cluster=cluster,
            task_definition=task_definition,
            container_name=container_name,
            subnets=subnets,
            security_groups=security_groups,
            assign_public_ip=assign_public_ip,
            items=tuple(item.point for item in acquired),
        )
    except Exception as exc:
        for item in acquired:
            try:
                mark_failed(s3, bucket, item, now)
            except Exception as rollback_error:
                exc.add_note(f"{item.key}: {rollback_error}")
        raise
    claimed = tuple(item.point for item in acquired)
    return DispatchResult(ran_task=True, claimed=claimed, missed=tuple(missed))


def _record_missed(s3: Any, bucket: str, plan: DuePlan, now: datetime) -> list[DuePoint]:
    recorded: list[DuePoint] = []
    for point in plan.missed:
        if record_missed(s3, bucket, point, now):
            recorded.append(point)
    return recorded
