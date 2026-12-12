"""Start one Fargate task for every point a dispatcher tick just claimed.

The batch is the ``SNAPSHOT_BATCH`` environment variable on the ``snapshot``
container. The image command is left alone so the pipeline entrypoint still
runs. The value is a JSON object::

    {"items": [{"game_id", "tip_utc", "point", "claim_key", "target_at"}, ...]}
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

from dispatcher.claims import claim_key
from dispatcher.plan import DuePoint
from dispatcher.points import format_utc

SNAPSHOT_BATCH_ENV = "SNAPSHOT_BATCH"


def run_snapshot_batch(
    ecs: Any,
    *,
    cluster: str,
    task_definition: str,
    container_name: str,
    subnets: Sequence[str],
    security_groups: Sequence[str],
    assign_public_ip: str,
    items: Sequence[DuePoint],
) -> None:
    """Call ``RunTask`` once. The caller skips this when ``items`` is empty."""
    if not items:
        raise ValueError("refusing to start a task with an empty batch")
    payload = {
        "items": [
            {
                "claim_key": claim_key(item.game_id, item.tip_utc, item.point),
                "game_id": item.game_id,
                "point": item.point,
                "target_at": format_utc(item.target_at),
                "tip_utc": format_utc(item.tip_utc),
            }
            for item in items
        ]
    }
    ecs.run_task(
        cluster=cluster,
        taskDefinition=task_definition,
        launchType="FARGATE",
        networkConfiguration={
            "awsvpcConfiguration": {
                "subnets": list(subnets),
                "securityGroups": list(security_groups),
                "assignPublicIp": assign_public_ip,
            }
        },
        overrides={
            "containerOverrides": [
                {
                    "name": container_name,
                    "environment": [
                        {
                            "name": SNAPSHOT_BATCH_ENV,
                            "value": json.dumps(payload, sort_keys=True),
                        }
                    ],
                }
            ]
        },
    )
