"""An in-memory S3 that behaves the way it does for the training role."""

from __future__ import annotations

from io import BytesIO


class S3Error(Exception):
    def __init__(self, status: int) -> None:
        super().__init__(status)
        self.response = {"ResponseMetadata": {"HTTPStatusCode": status}}


class WriteOnceS3:
    """Refuse what the training role is refused: a put without ``If-None-Match``."""

    def __init__(self) -> None:
        self.objects: dict[tuple[str, str], bytes] = {}

    def put_object(
        self, *, Bucket: str, Key: str, Body: bytes, IfNoneMatch: str | None = None
    ) -> None:
        if IfNoneMatch != "*":
            raise S3Error(403)
        if (Bucket, Key) in self.objects:
            raise S3Error(412)
        self.objects[(Bucket, Key)] = Body

    def get_object(self, *, Bucket: str, Key: str) -> dict[str, BytesIO]:
        if (Bucket, Key) not in self.objects:
            raise S3Error(404)
        return {"Body": BytesIO(self.objects[(Bucket, Key)])}
