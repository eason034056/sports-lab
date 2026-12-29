"""An in-memory bucket with the S3 rules the upload depends on."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from typing import Any

from botocore.exceptions import ClientError


class FakeBucket:
    """Store objects with an MD5 etag and enforce ``IfMatch`` and ``IfNoneMatch``.

    ``before_put`` maps a key to a callback that runs once, just before the
    first put to that key is judged. It stands in for another task.
    """

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.metadata: dict[str, dict[str, str]] = {}
        self.put_keys: list[str] = []
        self.before_put: dict[str, Callable[[], None]] = {}
        self.fail_on: str | None = None
        self.conflict = ("PreconditionFailed", 412)

    def head_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:
        if Key not in self.objects:
            raise _error("404", 404, "HeadObject")
        return {"ETag": self._etag(Key), "Metadata": dict(self.metadata[Key])}

    def put_object(self, **kwargs: Any) -> dict[str, str]:
        key = kwargs["Key"]
        interrupt = self.before_put.pop(key, None)
        if interrupt is not None:
            interrupt()
        if key == self.fail_on:
            raise _error("AccessDenied", 403, "PutObject")
        if kwargs.get("IfNoneMatch") == "*" and key in self.objects:
            raise _error(*self.conflict, "PutObject")
        if "IfMatch" in kwargs and kwargs["IfMatch"] != self._etag(key):
            raise _error(*self.conflict, "PutObject")
        self.objects[key] = kwargs["Body"]
        self.metadata[key] = dict(kwargs.get("Metadata", {}))
        self.put_keys.append(key)
        return {"ETag": self._etag(key)}

    def _etag(self, key: str) -> str:
        return f'"{hashlib.md5(self.objects[key]).hexdigest()}"'


def _error(code: str, status: int, operation: str) -> ClientError:
    return ClientError(
        {"Error": {"Code": code}, "ResponseMetadata": {"HTTPStatusCode": status}}, operation
    )
