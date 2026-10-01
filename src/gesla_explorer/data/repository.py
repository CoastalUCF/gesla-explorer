"""Station repository: resolves layer/station ids and serves station data.

Lookup order for a station's derived data (see :mod:`.derived`):

1. **Prebuilt** files in storage under ``derived/<collection>/<station_id>/``
   (produced by ``gesla-explorer build-derived`` and uploaded with the data).
   These are trusted as-is; rebuild them whenever the raw files change.
2. **Local cache** under ``GESLA_CACHE_DIR``, reused while the raw file's
   size and version are unchanged.
3. **Build now** from the raw file into the local cache.

Loaded hourly tables are kept in a small in-memory LRU cache. The local disk
cache is pruned (least recently used first) to ``GESLA_CACHE_MAX_GB``.
"""
from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO

import pandas as pd

from ..storage import ObjectInfo, Storage
from ..utils.lru import KeyedLocks, LRUCache
from .catalog import LayerCatalog
from .derived import (
    HOURLY_FILE, NATIVE_FILE, build_derived, is_fresh, load_hourly, read_meta, read_native,
)
from .gesla_format import read_header
from .layers import Collection, LayersConfig

logger = logging.getLogger(__name__)


class UnknownLayer(LookupError):
    pass


class UnknownStation(LookupError):
    pass


class StationFileMissing(LookupError):
    pass


@dataclass(frozen=True)
class StationRef:
    layer_id: str
    station_id: str
    collection: Collection
    key: str
    record: dict[str, Any]

    @property
    def cache_key(self) -> tuple[str, str]:
        return (self.collection.name, self.station_id)


@dataclass
class StationData:
    """In-memory view of one station's derived data."""

    hourly: pd.DataFrame
    meta: dict[str, Any]
    derived_dir: Path
    prebuilt_s3: bool = False

    @property
    def version(self) -> str:
        return f"{self.meta.get('source_size')}-{self.meta.get('source_version')}"

    @property
    def first_time(self) -> pd.Timestamp | None:
        return self.hourly.index[0] if len(self.hourly) else None

    @property
    def last_time(self) -> pd.Timestamp | None:
        return self.hourly.index[-1] if len(self.hourly) else None


class StationRepository:
    def __init__(
        self,
        storage: Storage,
        config: LayersConfig | None,
        catalogs: dict[str, LayerCatalog],
        cache_dir: Path,
        station_cache_items: int = 16,
        cache_max_bytes: int = 0,
    ) -> None:
        self.storage = storage
        self.config = config
        self.catalogs = catalogs
        self.cache_dir = Path(cache_dir)
        self.cache_max_bytes = cache_max_bytes
        self._stations: LRUCache[tuple[str, str], StationData] = LRUCache(station_cache_items)
        self._headers: LRUCache[str, dict[str, Any]] = LRUCache(512)
        self._build_locks = KeyedLocks()
        self._last_prune = 0.0

    # ------------------------------------------------------------------ lookup
    def layer(self, layer_id: str) -> LayerCatalog:
        catalog = self.catalogs.get(layer_id)
        if catalog is None:
            raise UnknownLayer(layer_id)
        return catalog

    def resolve(self, layer_id: str, station_id: str) -> StationRef:
        catalog = self.layer(layer_id)
        record = catalog.record(station_id)
        if record is None or self.config is None:
            raise UnknownStation(station_id)
        collection = self.config.collections.get(record["collection"])
        if collection is None:
            raise UnknownStation(station_id)
        return StationRef(
            layer_id=layer_id,
            station_id=station_id,
            collection=collection,
            key=collection.key_for(station_id),
            record=record,
        )

    # --------------------------------------------------------------- raw file
    def header(self, ref: StationRef) -> dict[str, Any]:
        return self._headers.get_or_create(ref.key, lambda: read_header(self.storage, ref.key))

    def raw_info(self, ref: StationRef) -> ObjectInfo:
        info = self.storage.stat(ref.key)
        if info is None:
            raise StationFileMissing(ref.key)
        return info

    def open_raw(self, ref: StationRef) -> BinaryIO:
        return self.storage.open(ref.key)

    def local_raw_path(self, ref: StationRef) -> Path | None:
        return self.storage.local_path(ref.key)

    def public_url(self, ref: StationRef) -> str | None:
        """Permanent public link configured for the station's collection."""
        return ref.collection.public_url_for(ref.station_id)

    def download_url(self, ref: StationRef) -> str | None:
        """Where a client should fetch the original file: the collection's
        public link if it has one, else a storage link (presigned on S3),
        else ``None`` (the app streams the file itself)."""
        return self.public_url(ref) or self.storage.download_url(ref.key, ref.station_id)

    # ----------------------------------------------------------- derived data
    def station_data(self, ref: StationRef) -> StationData:
        return self._stations.get_or_create(ref.cache_key, lambda: self._load(ref))

    def native_series(
        self, ref: StationRef, start: pd.Timestamp | None, end: pd.Timestamp | None
    ) -> pd.Series:
        data = self.station_data(ref)
        native_path = data.derived_dir / NATIVE_FILE
        if data.prebuilt_s3:
            with self._build_locks.hold(("native",) + ref.cache_key):
                if not native_path.exists():
                    key = self._prebuilt_key(ref, NATIVE_FILE)
                    self.storage.download_to(key, native_path)
        elif not native_path.exists():
            # Pruned from the disk cache while the hourly table stayed in memory.
            self._stations.pop(ref.cache_key)
            data = self.station_data(ref)
            native_path = data.derived_dir / NATIVE_FILE
        self._touch(native_path)
        return read_native(native_path, start, end)

    def _prebuilt_key(self, ref: StationRef, filename: str) -> str:
        return f"derived/{ref.collection.name}/{ref.station_id}/{filename}"

    def _load(self, ref: StationRef) -> StationData:
        started = time.perf_counter()
        derived_dir, prebuilt_s3 = self._ensure_derived(ref)
        hourly, meta = load_hourly(derived_dir / HOURLY_FILE)
        logger.debug(
            "Loaded %s (%d hourly rows) in %.2fs", ref.station_id, len(hourly),
            time.perf_counter() - started,
        )
        return StationData(hourly=hourly, meta=meta, derived_dir=derived_dir, prebuilt_s3=prebuilt_s3)

    def _ensure_derived(self, ref: StationRef) -> tuple[Path, bool]:
        """Return (folder holding hourly/native parquet, came_from_s3_prebuilt)."""
        with self._build_locks.hold(ref.cache_key):
            prebuilt_key = self._prebuilt_key(ref, HOURLY_FILE)

            # 1. Prebuilt, directly readable on disk (local storage backend).
            local = self.storage.local_path(prebuilt_key)
            if local is not None:
                if local.is_file():
                    return local.parent, False
            else:
                # 1b. Prebuilt in remote storage: mirror into the cache.
                info = self.storage.stat(prebuilt_key)
                if info is not None:
                    folder = self.cache_dir / "prebuilt" / ref.collection.name / ref.station_id
                    target = folder / HOURLY_FILE
                    marker = folder / "version.txt"
                    if not (target.is_file() and marker.is_file()
                            and marker.read_text(encoding="utf-8") == info.version):
                        (folder / NATIVE_FILE).unlink(missing_ok=True)
                        self.storage.download_to(prebuilt_key, target)
                        marker.write_text(info.version, encoding="utf-8")
                        self._prune_cache()
                    self._touch(target)
                    return folder, True

            # 2. Local cache built from the raw file.
            source = self.raw_info(ref)
            folder = self.cache_dir / "derived" / ref.collection.name / ref.station_id
            hourly_path = folder / HOURLY_FILE
            if hourly_path.is_file() and (folder / NATIVE_FILE).is_file():
                try:
                    if is_fresh(read_meta(hourly_path), source):
                        self._touch(hourly_path)
                        return folder, False
                except Exception:
                    logger.warning("Unreadable cached data for %s; rebuilding", ref.station_id)

            # 3. Build from the raw file.
            started = time.perf_counter()
            with self.storage.open(ref.key) as stream:
                build_derived(stream, folder, station_id=ref.station_id, source=source)
            logger.info(
                "Built derived data for %s (%.1f MB) in %.1fs",
                ref.station_id, source.size / 1e6, time.perf_counter() - started,
            )
            self._prune_cache()
            return folder, False

    # ------------------------------------------------------------ cache budget
    @staticmethod
    def _touch(path: Path) -> None:
        try:
            os.utime(path, None)
        except OSError:
            pass

    def _prune_cache(self) -> None:
        """Delete least-recently-used cached files beyond the size budget."""
        if self.cache_max_bytes <= 0 or not self.cache_dir.is_dir():
            return
        now = time.monotonic()
        if now - self._last_prune < 30:
            return
        self._last_prune = now
        files = []
        for path in self.cache_dir.rglob("*.parquet"):
            try:
                st = path.stat()
            except OSError:
                continue
            files.append((st.st_mtime, st.st_size, path))
        total = sum(size for _, size, _ in files)
        if total <= self.cache_max_bytes:
            return
        target = int(self.cache_max_bytes * 0.9)
        for _, size, path in sorted(files):
            if total <= target:
                break
            try:
                path.unlink()
                total -= size
            except OSError:
                continue  # in use (e.g. open on Windows); try the next one
        logger.info("Pruned derived-data cache to %.1f GB", total / 1024**3)
