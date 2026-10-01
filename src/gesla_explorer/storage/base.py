"""Storage abstraction.

The rest of the application never touches the filesystem or S3 directly:
it reads station files, catalogs and prebuilt derivatives through a
:class:`Storage`, addressed by *keys*. A key is a POSIX-style path relative
to the storage root (``"GESLA4.1/aberdeen-abe-gbr-bodc"``,
``"catalog/layers.json"``); the local backend additionally accepts absolute
paths so a development machine can point a collection at an existing folder
without copying it.

Keys are only ever taken from the catalogs this application builds, never
from request input, so user-supplied text is never turned into a path.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import BinaryIO


@dataclass(frozen=True)
class ObjectInfo:
    """Size plus an opaque version token (mtime-based locally, ETag on S3)."""

    key: str
    size: int
    version: str


class StorageError(RuntimeError):
    """Raised for storage misconfiguration or unexpected backend failures."""


def validate_relative_key(key: str) -> str:
    """Reject keys that could escape the storage root."""
    if not key or key.startswith("/") or "\\" in key:
        raise StorageError(f"invalid storage key: {key!r}")
    parts = PurePosixPath(key).parts
    if any(part in ("..", ".") for part in parts):
        raise StorageError(f"invalid storage key: {key!r}")
    return key


class Storage(ABC):
    """Read-mostly object storage interface."""

    @abstractmethod
    def stat(self, key: str) -> ObjectInfo | None:
        """Metadata for ``key``, or ``None`` if it does not exist."""

    @abstractmethod
    def open(self, key: str) -> BinaryIO:
        """A readable binary stream. The caller must close it."""

    @abstractmethod
    def read_range(self, key: str, start: int, length: int) -> bytes:
        """Up to ``length`` bytes starting at ``start`` (fewer at end of object)."""

    @abstractmethod
    def read_bytes(self, key: str) -> bytes:
        """The whole object. Only used for small objects such as catalogs."""

    @abstractmethod
    def write_bytes(self, key: str, data: bytes) -> None:
        """Create or replace an object (used by the catalog builder)."""

    @abstractmethod
    def list(self, prefix: str) -> Iterator[ObjectInfo]:
        """Objects directly under ``prefix`` (a collection folder)."""

    @abstractmethod
    def download_to(self, key: str, destination: Path) -> None:
        """Copy an object to a local file."""

    def local_path(self, key: str) -> Path | None:
        """Filesystem path if the object is directly readable on disk."""
        return None

    def download_url(self, key: str, filename: str) -> str | None:
        """A time-limited direct download URL, if the backend supports it."""
        return None

    @abstractmethod
    def describe(self) -> str:
        """Human-readable location, for logs and ``gesla-explorer check``."""
