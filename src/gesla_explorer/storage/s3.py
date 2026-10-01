"""Amazon S3 storage backend.

Requires ``boto3`` (``pip install ".[s3]"``). Credentials come from the
standard AWS chain (instance/task role in production, ``AWS_PROFILE`` or
``AWS_ACCESS_KEY_ID``/``AWS_SECRET_ACCESS_KEY`` locally), never from this
application's own configuration.

The web server itself only needs ``s3:GetObject`` and ``s3:ListBucket`` on
the data prefix. ``write_bytes`` is used exclusively by the catalog-building
command, which can run with separate, write-capable credentials.

Raw station downloads are served as presigned URLs, so file bytes flow from
S3 straight to the user rather than through the application server.
"""
from __future__ import annotations

import io
from collections.abc import Iterator
from pathlib import Path
from typing import Any, BinaryIO

from .base import ObjectInfo, Storage, StorageError, validate_relative_key

_NOT_FOUND_CODES = {"404", "NoSuchKey", "NotFound"}


def _error_code(exc: Exception) -> str | None:
    response = getattr(exc, "response", None)
    if isinstance(response, dict):
        return str(response.get("Error", {}).get("Code"))
    return None


class _BodyReader(io.RawIOBase):
    """Adapts a botocore ``StreamingBody`` to a standard raw binary stream,
    so it can be wrapped in ``io.BufferedReader``/``io.TextIOWrapper`` and
    handed to pandas or copied chunk-wise into a ZIP archive."""

    def __init__(self, body: Any) -> None:
        self._body = body

    def readable(self) -> bool:
        return True

    def readinto(self, buffer) -> int:
        data = self._body.read(len(buffer))
        n = len(data)
        buffer[:n] = data
        return n

    def close(self) -> None:
        try:
            self._body.close()
        finally:
            super().close()


class S3Storage(Storage):
    def __init__(
        self,
        bucket: str,
        prefix: str = "",
        region: str | None = None,
        endpoint_url: str | None = None,
        presign_expiry_s: int = 3600,
        client: Any = None,
    ) -> None:
        self.bucket = bucket
        self.prefix = prefix
        self.presign_expiry_s = presign_expiry_s
        if client is None:
            try:
                import boto3
                from botocore.config import Config
            except ImportError as exc:  # pragma: no cover - exercised only without boto3
                raise StorageError(
                    "S3 storage requires boto3. Install it with: pip install '.[s3]'"
                ) from exc
            client = boto3.client(
                "s3",
                region_name=region,
                endpoint_url=endpoint_url,
                config=Config(
                    retries={"max_attempts": 5, "mode": "standard"},
                    max_pool_connections=32,
                ),
            )
        self._client = client

    def _full_key(self, key: str) -> str:
        if key.startswith("/") or (len(key) > 1 and key[1] == ":"):
            raise StorageError(
                f"absolute paths are not valid S3 keys: {key!r} "
                "(collection paths in catalog/layers.json must be relative for S3)"
            )
        return f"{self.prefix}{validate_relative_key(key)}"

    def _relative(self, full_key: str) -> str:
        return full_key[len(self.prefix):] if self.prefix else full_key

    def stat(self, key: str) -> ObjectInfo | None:
        try:
            head = self._client.head_object(Bucket=self.bucket, Key=self._full_key(key))
        except Exception as exc:
            if _error_code(exc) in _NOT_FOUND_CODES:
                return None
            raise
        return ObjectInfo(
            key=key,
            size=int(head["ContentLength"]),
            version=str(head.get("ETag", "")).strip('"'),
        )

    def open(self, key: str) -> BinaryIO:
        obj = self._client.get_object(Bucket=self.bucket, Key=self._full_key(key))
        return io.BufferedReader(_BodyReader(obj["Body"]), buffer_size=1024 * 1024)

    def read_range(self, key: str, start: int, length: int) -> bytes:
        if length <= 0:
            return b""
        try:
            obj = self._client.get_object(
                Bucket=self.bucket,
                Key=self._full_key(key),
                Range=f"bytes={start}-{start + length - 1}",
            )
        except Exception as exc:
            if _error_code(exc) == "InvalidRange":
                return b""
            raise
        return obj["Body"].read()

    def read_bytes(self, key: str) -> bytes:
        obj = self._client.get_object(Bucket=self.bucket, Key=self._full_key(key))
        return obj["Body"].read()

    def write_bytes(self, key: str, data: bytes) -> None:
        self._client.put_object(Bucket=self.bucket, Key=self._full_key(key), Body=data)

    def list(self, prefix: str) -> Iterator[ObjectInfo]:
        full_prefix = self._full_key(prefix.rstrip("/")) + "/"
        paginator = self._client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=self.bucket, Prefix=full_prefix, Delimiter="/"):
            for item in page.get("Contents", []):
                full_key = item["Key"]
                name = full_key[len(full_prefix):]
                if not name or name.startswith("."):
                    continue
                yield ObjectInfo(
                    key=self._relative(full_key),
                    size=int(item["Size"]),
                    version=str(item.get("ETag", "")).strip('"'),
                )

    def download_to(self, key: str, destination: Path) -> None:
        destination.parent.mkdir(parents=True, exist_ok=True)
        tmp = destination.with_name(destination.name + ".part")
        with tmp.open("wb") as fh:
            self._client.download_fileobj(self.bucket, self._full_key(key), fh)
        tmp.replace(destination)

    def download_url(self, key: str, filename: str) -> str | None:
        safe_name = filename.replace('"', "")
        return self._client.generate_presigned_url(
            "get_object",
            Params={
                "Bucket": self.bucket,
                "Key": self._full_key(key),
                "ResponseContentDisposition": f'attachment; filename="{safe_name}"',
            },
            ExpiresIn=self.presign_expiry_s,
        )

    def describe(self) -> str:
        return f"s3://{self.bucket}/{self.prefix}"
