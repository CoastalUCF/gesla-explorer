"""Station catalogs: one compact JSON document per layer.

A catalog holds the map-facing metadata of every station in a layer (name,
position, record span, file size, ...). It is built once, offline, by
``gesla-explorer build-catalog`` and stored next to the data as
``catalog/<layer_id>.json``. The web server only *loads* catalogs, so it
starts in well under a second and never scans thousands of file headers,
which on S3 would mean thousands of billable requests per restart.

Rows are stored column-oriented (``fields`` + ``rows``) which keeps the
document small; the API serves it as-is.
"""
from __future__ import annotations

import hashlib
import json
import logging
import time
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any

from ..storage import ObjectInfo, Storage
from .gesla_format import read_header
from .layers import Collection, LayersConfig, LayerSpec, layer_members

logger = logging.getLogger(__name__)

CATALOG_SCHEMA_VERSION = 1
FIELDS: tuple[str, ...] = (
    "id", "collection", "name", "code", "country", "contributor",
    "lat", "lon", "start", "end", "years", "gauge_type", "quality", "bytes", "badge",
)
_FIELD_INDEX = {name: i for i, name in enumerate(FIELDS)}


def catalog_key(layer_id: str) -> str:
    return f"catalog/{layer_id}.json"


def _record_from_header(
    station_id: str, collection: Collection, header: dict[str, Any], size: int
) -> list[Any]:
    start = header.get("start_date")
    end = header.get("end_date")
    lat = header.get("latitude")
    lon = header.get("longitude")
    return [
        station_id,
        collection.name,
        collection.clean_name(header.get("site_name")) or station_id,
        header.get("site_code"),
        header.get("country"),
        collection.clean_contributor(header.get("contributor")),
        round(lat, 6) if lat is not None else None,
        round(lon, 6) if lon is not None else None,
        start.date().isoformat() if start else None,
        end.date().isoformat() if end else None,
        header.get("number_of_years"),
        header.get("gauge_type"),
        header.get("overall_record_quality"),
        size,
        collection.badge,
    ]


def build_layer_catalog(
    storage: Storage,
    config: LayersConfig,
    spec: LayerSpec,
    workers: int = 16,
    progress: Callable[[int, int], None] | None = None,
) -> dict[str, Any]:
    """Read every member's header and return the catalog document."""
    members = layer_members(storage, config, spec)
    total = len(members)

    def work(member: tuple[str, Collection, ObjectInfo | None]):
        station_id, collection, info = member
        key = collection.key_for(station_id)
        try:
            info = info or storage.stat(key)
            if info is None:
                return station_id, None, "file not found"
            header = read_header(storage, key)
            return station_id, _record_from_header(station_id, collection, header, info.size), None
        except Exception as exc:  # one bad file must not abort the whole build
            return station_id, None, f"{type(exc).__name__}: {exc}"

    rows: list[list[Any]] = []
    skipped: list[dict[str, str]] = []
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        for done, (station_id, row, error) in enumerate(pool.map(work, members), start=1):
            if row is not None:
                rows.append(row)
            else:
                skipped.append({"id": station_id, "reason": error or "unknown error"})
                logger.warning("Skipping %s in layer %s: %s", station_id, spec.id, error)
            if progress and (done % 500 == 0 or done == total):
                progress(done, total)

    rows.sort(key=lambda r: r[0])
    return {
        "schema_version": CATALOG_SCHEMA_VERSION,
        "layer": spec.id,
        "label": spec.label,
        "built_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "station_count": len(rows),
        "total_bytes": sum(r[_FIELD_INDEX["bytes"]] or 0 for r in rows),
        "fields": list(FIELDS),
        "rows": rows,
        "skipped": skipped,
    }


def build_catalogs(
    storage: Storage,
    config: LayersConfig,
    layer_ids: Iterable[str] | None = None,
    workers: int = 16,
    log: Callable[[str], None] = print,
) -> list[str]:
    """Build and store catalogs for the given layers (default: all)."""
    wanted = list(layer_ids) if layer_ids else [spec.id for spec in config.layers]
    written: list[str] = []
    for layer_id in wanted:
        spec = config.layer(layer_id)
        if spec is None:
            raise ValueError(f"unknown layer '{layer_id}'")
        log(f"Building catalog for layer '{layer_id}' ...")
        started = time.time()
        doc = build_layer_catalog(
            storage, config, spec, workers=workers,
            progress=lambda done, total: log(f"  {done}/{total} headers read"),
        )
        key = catalog_key(layer_id)
        storage.write_bytes(key, json.dumps(doc, separators=(",", ":")).encode("utf-8"))
        log(
            f"  wrote {key}: {doc['station_count']} stations, "
            f"{len(doc['skipped'])} skipped, {time.time() - started:.1f}s"
        )
        written.append(key)
    return written


@dataclass
class LayerCatalog:
    """A loaded catalog plus a pre-serialised API payload."""

    spec: LayerSpec
    built_at: str
    fields: tuple[str, ...]
    rows: list[list[Any]]
    index: dict[str, int]
    total_bytes: int
    payload: bytes
    etag: str

    def __len__(self) -> int:
        return len(self.rows)

    def record(self, station_id: str) -> dict[str, Any] | None:
        i = self.index.get(station_id)
        if i is None:
            return None
        return dict(zip(self.fields, self.rows[i]))


def _normalise_rows(fields: list[str], rows: list[list[Any]]) -> list[list[Any]]:
    """Reorder rows to the current FIELDS layout, tolerating older catalogs."""
    if tuple(fields) == FIELDS:
        return rows
    positions = [fields.index(name) if name in fields else None for name in FIELDS]
    return [[row[p] if p is not None else None for p in positions] for row in rows]


def load_catalogs(storage: Storage, config: LayersConfig) -> dict[str, LayerCatalog]:
    """Load every layer catalog that exists; missing ones are logged and skipped."""
    catalogs: dict[str, LayerCatalog] = {}
    for spec in config.layers:
        key = catalog_key(spec.id)
        if storage.stat(key) is None:
            logger.warning(
                "No catalog for layer '%s' (%s). Run: gesla-explorer build-catalog", spec.id, key
            )
            continue
        doc = json.loads(storage.read_bytes(key).decode("utf-8"))
        if doc.get("schema_version") != CATALOG_SCHEMA_VERSION:
            logger.warning("Catalog %s has an unsupported schema version; rebuild it", key)
            continue
        rows = _normalise_rows(doc.get("fields", []), doc.get("rows", []))
        payload_doc = {
            "layer": spec.id,
            "label": spec.label,
            "built_at": doc.get("built_at"),
            "station_count": len(rows),
            "total_bytes": doc.get("total_bytes"),
            "fields": list(FIELDS),
            "rows": rows,
        }
        payload = json.dumps(payload_doc, separators=(",", ":")).encode("utf-8")
        catalogs[spec.id] = LayerCatalog(
            spec=spec,
            built_at=str(doc.get("built_at")),
            fields=FIELDS,
            rows=rows,
            index={row[0]: i for i, row in enumerate(rows)},
            total_bytes=int(doc.get("total_bytes") or 0),
            payload=payload,
            etag=hashlib.sha1(payload).hexdigest()[:20],
        )
        logger.info("Loaded catalog '%s': %d stations", spec.id, len(rows))
    return catalogs
