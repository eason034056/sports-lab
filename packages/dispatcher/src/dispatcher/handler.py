"""Lambda entry point. This module does not connect to Postgres.

The function runs outside the VPC. It reads ``schedule.json``, claims due
points in S3, and starts one Fargate task. The task, which is inside the
VPC, is what copies claim status into ``snapshot_runs``.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from dispatcher.dispatch import dispatch
from dispatcher.schedule_doc import ScheduleDocumentError


@dataclass(frozen=True)
class RuntimeConfig:
    """Bucket, cluster, and network values the function reads from the environment."""

    bucket: str
    schedule_key: str
    cluster: str
    task_definition: str
    container_name: str
    subnets: tuple[str, ...]
    security_groups: tuple[str, ...]
    assign_public_ip: str


def load_runtime_config() -> RuntimeConfig:
    """Read the dispatcher settings. Missing required values raise RuntimeError."""
    subnets = _csv(os.environ.get("ECS_SUBNETS", ""))
    groups = _csv(os.environ.get("ECS_SECURITY_GROUPS", ""))
    if not subnets or not groups:
        raise RuntimeError("ECS_SUBNETS and ECS_SECURITY_GROUPS are required")
    return RuntimeConfig(
        bucket=_required("SCHEDULE_BUCKET"),
        schedule_key=_optional("SCHEDULE_KEY", "schedule.json"),
        cluster=_required("ECS_CLUSTER"),
        task_definition=_required("ECS_TASK_DEFINITION"),
        container_name=_optional("ECS_CONTAINER_NAME", "snapshot"),
        subnets=tuple(subnets),
        security_groups=tuple(groups),
        assign_public_ip=_optional("ECS_ASSIGN_PUBLIC_IP", "ENABLED"),
    )


def handler(event: object, context: object) -> dict[str, object]:
    """Handle one EventBridge tick. ``event`` and ``context`` are unused."""
    del event, context
    import boto3

    config = load_runtime_config()
    s3 = boto3.client("s3")
    ecs = boto3.client("ecs")
    schedule = _read_schedule(s3, config.bucket, config.schedule_key)
    result = dispatch(
        s3=s3,
        ecs=ecs,
        schedule=schedule,
        now=datetime.now(UTC),
        bucket=config.bucket,
        cluster=config.cluster,
        task_definition=config.task_definition,
        subnets=config.subnets,
        security_groups=config.security_groups,
        container_name=config.container_name,
        assign_public_ip=config.assign_public_ip,
    )
    return {
        "ran_task": result.ran_task,
        "claimed": [item.point for item in result.claimed],
        "missed": [item.point for item in result.missed],
    }


def _read_schedule(s3: Any, bucket: str, key: str) -> dict[str, Any]:
    obj = s3.get_object(Bucket=bucket, Key=key)
    raw = obj["Body"].read()
    if not isinstance(raw, str):
        raw = raw.decode("utf-8")
    payload = json.loads(raw)
    if not isinstance(payload, dict):
        raise ScheduleDocumentError("schedule document must be an object")
    return payload


def _required(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"{name} is required")
    return value


def _optional(name: str, default: str) -> str:
    value = os.environ.get(name, "").strip()
    return value or default


def _csv(value: str) -> list[str]:
    return [part.strip() for part in value.split(",") if part.strip()]
