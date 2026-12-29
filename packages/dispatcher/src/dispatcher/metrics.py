"""CloudWatch metrics that the dispatcher sends through its own log.

CloudWatch Logs reads a line in the embedded metric format and creates the
metric, so the function needs no permission beyond writing logs.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import datetime

from dispatcher.plan import DuePoint

NAMESPACE = "SportsLab/Pipelines"
MISSED_POINTS = "MissedPoints"


def report_missed_points(points: Sequence[DuePoint], now: datetime) -> None:
    """Send how many snapshot points were just lost, and name them in the log."""
    directive = {
        "Namespace": NAMESPACE,
        "Dimensions": [[]],
        "Metrics": [{"Name": MISSED_POINTS, "Unit": "Count"}],
    }
    print(
        json.dumps(
            {
                "_aws": {
                    "Timestamp": int(now.timestamp() * 1000),
                    "CloudWatchMetrics": [directive],
                },
                MISSED_POINTS: len(points),
                "points": [f"{point.game_id}/{point.point}" for point in points],
            }
        )
    )
