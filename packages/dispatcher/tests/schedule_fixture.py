"""Shared schedule fixture and in-memory AWS stand-ins for dispatcher tests.

The module is not named conftest. Pytest loads every tests/conftest.py as
the same module name, so a helper imported from conftest can resolve to
another package once the full suite is collected.
"""

from __future__ import annotations

import io
import json
from datetime import datetime
from pathlib import Path
from typing import Any

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "synthetic" / "schedule.json"


def schedule_document() -> dict[str, Any]:
    """Return the synthetic schedule.json published by the ingest schema."""
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def tip_of(game_id: int) -> datetime:
    """Return one fixture game's tip as an aware datetime."""
    for game in schedule_document()["games"]:
        if game["game_id"] == game_id:
            return datetime.fromisoformat(game["tip_utc"])
    raise AssertionError(f"fixture has no game {game_id}")


class PreconditionFailed(Exception):
    """S3 conditional write rejected. Matches the 412 shape the dispatcher reads."""

    def __init__(self) -> None:
        super().__init__("PreconditionFailed")
        self.response = {
            "Error": {"Code": "PreconditionFailed"},
            "ResponseMetadata": {"HTTPStatusCode": 412},
        }


class ConditionalRequestConflict(Exception):
    """S3 conditional write lost a race. Matches the 409 shape real PutObject returns."""

    def __init__(self) -> None:
        super().__init__("ConditionalRequestConflict")
        self.response = {
            "Error": {"Code": "ConditionalRequestConflict"},
            "ResponseMetadata": {"HTTPStatusCode": 409},
        }


class FakeS3:
    """In-memory S3 that enforces If-None-Match and If-Match."""

    def __init__(
        self,
        *,
        reject_if_match: bool = False,
        conflict_code: str = "PreconditionFailed",
        fail_failed_keys: frozenset[str] = frozenset(),
    ) -> None:
        self.objects: dict[str, tuple[bytes, str]] = {}
        self.puts: list[dict[str, Any]] = []
        self.reject_if_match = reject_if_match
        self.conflict_code = conflict_code
        self.fail_failed_keys = fail_failed_keys
        self._serial = 0

    def put_object(self, **kwargs: Any) -> dict[str, str]:
        """Store an object when the conditional headers match the current etag."""
        key = kwargs["Key"]
        self.puts.append(kwargs)
        body = kwargs["Body"]
        if isinstance(body, str):
            body = body.encode("utf-8")
        document = json.loads(body)
        if key in self.fail_failed_keys and document.get("status") == "failed":
            raise RuntimeError("mark_failed failed")
        existing = self.objects.get(key)
        if kwargs.get("IfNoneMatch") == "*" and existing is not None:
            raise self._conflict()
        if "IfMatch" in kwargs and (
            self.reject_if_match or existing is None or existing[1] != kwargs["IfMatch"]
        ):
            raise self._conflict()
        self._serial += 1
        etag = f'"{self._serial}"'
        self.objects[key] = (body, etag)
        return {"ETag": etag}

    def _conflict(self) -> Exception:
        if self.conflict_code == "ConditionalRequestConflict":
            return ConditionalRequestConflict()
        return PreconditionFailed()

    def get_object(self, **kwargs: Any) -> dict[str, Any]:
        """Return the stored body and etag."""
        body, etag = self.objects[kwargs["Key"]]
        return {"Body": io.BytesIO(body), "ETag": etag}

    def stored(self, key: str) -> dict[str, Any]:
        """Parse one stored object as JSON."""
        body, _etag = self.objects[key]
        return json.loads(body.decode("utf-8"))


class FakeEcs:
    """Records RunTask calls, raises, or returns a placement result."""

    def __init__(
        self,
        error: BaseException | None = None,
        response: dict[str, Any] | None = None,
    ) -> None:
        self.calls: list[dict[str, Any]] = []
        self.error = error
        self.response = response

    def run_task(self, **kwargs: Any) -> dict[str, Any]:
        """Append the call unless this double was built to fail."""
        if self.error is not None:
            raise self.error
        self.calls.append(kwargs)
        if self.response is not None:
            return self.response
        return {
            "tasks": [{"taskArn": "arn:aws:ecs:us-east-1:000000000000:task/synthetic"}],
            "failures": [],
        }


def dispatch_kwargs(now: datetime, s3: FakeS3, ecs: FakeEcs, **overrides: Any) -> dict[str, Any]:
    """Keyword arguments for one dispatcher tick against the synthetic schedule."""
    arguments: dict[str, Any] = {
        "s3": s3,
        "ecs": ecs,
        "schedule": schedule_document(),
        "now": now,
        "bucket": "synthetic-raw",
        "cluster": "sports-lab",
        "task_definition": "snapshot",
        "subnets": ("subnet-a",),
        "security_groups": ("sg-a",),
    }
    arguments.update(overrides)
    return arguments
