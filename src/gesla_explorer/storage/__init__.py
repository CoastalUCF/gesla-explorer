"""Storage backends (local folder or Amazon S3), selected by configuration."""
from __future__ import annotations

from ..config import Settings
from .base import ObjectInfo, Storage, StorageError
from .local import LocalStorage

__all__ = ["ObjectInfo", "Storage", "StorageError", "LocalStorage", "create_storage"]


def create_storage(settings: Settings) -> Storage:
    """Instantiate the backend named by ``GESLA_STORAGE``."""
    if settings.storage == "local":
        return LocalStorage(settings.data_dir)
    if settings.storage == "s3":
        from .s3 import S3Storage

        return S3Storage(
            bucket=settings.s3_bucket or "",
            prefix=settings.s3_prefix,
            region=settings.s3_region,
            endpoint_url=settings.s3_endpoint_url,
            presign_expiry_s=settings.presign_expiry_s,
        )
    raise StorageError(f"unknown storage backend: {settings.storage!r}")
