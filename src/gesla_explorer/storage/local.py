"""Local filesystem storage backend."""
from __future__ import annotations

import os
import shutil
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import BinaryIO

from .base import ObjectInfo, Storage, validate_relative_key


class LocalStorage(Storage):
    """Objects are files under ``root``.

    Absolute keys are also accepted, which lets a collection in
    ``catalog/layers.json`` point at an existing folder elsewhere on the same
    machine (useful for development; shareable data folders should always
    use relative collection paths).
    """

    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    def _resolve(self, key: str) -> Path:
        path = Path(key)
        if path.is_absolute():
            return path
        return self.root / validate_relative_key(key)

    def stat(self, key: str) -> ObjectInfo | None:
        path = self._resolve(key)
        try:
            st = path.stat()
        except (FileNotFoundError, NotADirectoryError):
            return None
        if not path.is_file():
            return None
        return ObjectInfo(key=key, size=st.st_size, version=f"{st.st_size}-{st.st_mtime_ns}")

    def open(self, key: str) -> BinaryIO:
        return self._resolve(key).open("rb")

    def read_range(self, key: str, start: int, length: int) -> bytes:
        with self._resolve(key).open("rb") as fh:
            fh.seek(start)
            return fh.read(length)

    def read_bytes(self, key: str) -> bytes:
        return self._resolve(key).read_bytes()

    def write_bytes(self, key: str, data: bytes) -> None:
        path = self._resolve(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
            os.replace(tmp_name, path)
        except BaseException:
            Path(tmp_name).unlink(missing_ok=True)
            raise

    def list(self, prefix: str) -> Iterator[ObjectInfo]:
        folder = self._resolve(prefix.rstrip("/"))
        if not folder.is_dir():
            return
        key_prefix = prefix.rstrip("/")
        with os.scandir(folder) as entries:
            for entry in entries:
                if entry.is_file() and not entry.name.startswith("."):
                    st = entry.stat()
                    yield ObjectInfo(
                        key=f"{key_prefix}/{entry.name}",
                        size=st.st_size,
                        version=f"{st.st_size}-{st.st_mtime_ns}",
                    )

    def download_to(self, key: str, destination: Path) -> None:
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(self._resolve(key), destination)

    def local_path(self, key: str) -> Path | None:
        return self._resolve(key)

    def describe(self) -> str:
        return f"local folder {self.root}"
