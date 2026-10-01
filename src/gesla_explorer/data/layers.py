"""Collections and layers, defined in ``catalog/layers.json``.

A **collection** is a folder (storage prefix) of station files. A **layer**
is a named set of stations shown on the map: either every file in one
collection, or an explicit manifest (a CSV of ``station_id,collection``
rows) that can mix collections. For GESLA this expresses both the full
dataset and a deduplicated view without duplicating any files; how a
manifest is produced is outside the scope of this application.

Example::

    {
      "schema_version": 1,
      "title": "GESLA",
      "website": "https://gesla.org",
      "citation": "...",
      "collections": {
        "gesla4": {"path": "GESLA4.1", "public_url": "https://cdn.example.org/v4-1/"},
        "gesla4_merged": {"path": "GESLA4.1_merged", "badge": "Merged record"}
      },
      "layers": [
        {"id": "gesla4", "label": "All records", "collection": "gesla4", "default": true},
        {"id": "gesla4_dedup", "label": "Deduplicated", "manifest": "manifests/gesla4_dedup.csv"}
      ]
    }

See ``docs/DATA.md`` for every supported option.
"""
from __future__ import annotations

import csv
import io
import json
import re
from dataclasses import dataclass, field
from urllib.parse import quote

from ..storage import ObjectInfo, Storage

LAYERS_CONFIG_KEY = "catalog/layers.json"
SUPPORTED_SCHEMA_VERSION = 1

_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_\-]*$")


class LayersConfigError(ValueError):
    """Raised when ``catalog/layers.json`` or a manifest is invalid."""


def is_valid_station_id(station_id: str) -> bool:
    """Station ids are file names; reject anything that is not a plain name."""
    return bool(station_id) and not (
        "/" in station_id or "\\" in station_id or station_id.startswith(".")
    )


@dataclass(frozen=True)
class Collection:
    name: str
    path: str
    label: str = ""
    badge: str | None = None
    strip_name_suffix: str | None = None
    contributor_regex: str | None = None
    public_url: str | None = None
    _compiled: re.Pattern | None = field(default=None, compare=False, repr=False)

    def key_for(self, station_id: str) -> str:
        return f"{self.path.rstrip('/')}/{station_id}"

    def public_url_for(self, station_id: str) -> str | None:
        """Permanent public download link (e.g. a CDN in front of the data
        bucket), or ``None`` when the collection has none.

        ``public_url`` is either a template containing ``{id}`` or a base URL
        to which the station id is appended. The id is percent-encoded, so
        ``@`` becomes ``%40``.
        """
        if not self.public_url:
            return None
        encoded = quote(station_id, safe="")
        if "{id}" in self.public_url:
            return self.public_url.replace("{id}", encoded)
        return self.public_url + encoded

    def clean_name(self, name: str | None) -> str | None:
        if name and self.strip_name_suffix and name.endswith(self.strip_name_suffix):
            return name[: -len(self.strip_name_suffix)] or name
        return name

    def clean_contributor(self, contributor: str | None) -> str | None:
        if contributor and self._compiled is not None:
            match = self._compiled.search(contributor)
            if match and match.groups():
                return match.group(1).strip()
        return contributor


@dataclass(frozen=True)
class LayerSpec:
    id: str
    label: str
    description: str = ""
    collection: str | None = None
    manifest: str | None = None
    default: bool = False


@dataclass(frozen=True)
class LayersConfig:
    collections: dict[str, Collection]
    layers: list[LayerSpec]
    title: str = "Station layers"
    website: str | None = None
    citation: str | None = None

    def layer(self, layer_id: str) -> LayerSpec | None:
        return next((spec for spec in self.layers if spec.id == layer_id), None)

    @property
    def default_layer_id(self) -> str | None:
        for spec in self.layers:
            if spec.default:
                return spec.id
        return self.layers[0].id if self.layers else None


def _require_str(obj: dict, key: str, where: str) -> str:
    value = obj.get(key)
    if not isinstance(value, str) or not value.strip():
        raise LayersConfigError(f"{where}: '{key}' must be a non-empty string")
    return value.strip()


def parse_layers_config(data: dict) -> LayersConfig:
    """Validate the decoded JSON document and build a :class:`LayersConfig`."""
    if not isinstance(data, dict):
        raise LayersConfigError("layers.json must contain a JSON object")
    version = data.get("schema_version", SUPPORTED_SCHEMA_VERSION)
    if version != SUPPORTED_SCHEMA_VERSION:
        raise LayersConfigError(f"unsupported layers.json schema_version {version!r}")

    raw_collections = data.get("collections")
    if not isinstance(raw_collections, dict) or not raw_collections:
        raise LayersConfigError("layers.json: 'collections' must be a non-empty object")

    collections: dict[str, Collection] = {}
    for name, spec in raw_collections.items():
        where = f"collection '{name}'"
        if not _ID_PATTERN.match(name):
            raise LayersConfigError(f"{where}: name may only use letters, digits, '_' and '-'")
        if isinstance(spec, str):
            spec = {"path": spec}
        if not isinstance(spec, dict):
            raise LayersConfigError(f"{where}: must be an object or a path string")
        regex = spec.get("contributor_regex")
        try:
            compiled = re.compile(regex) if regex else None
        except re.error as exc:
            raise LayersConfigError(f"{where}: invalid contributor_regex: {exc}") from exc
        public_url = spec.get("public_url") or None
        if public_url is not None and (
            not isinstance(public_url, str) or not public_url.startswith(("https://", "http://"))
        ):
            raise LayersConfigError(f"{where}: public_url must be an http(s) URL")
        collections[name] = Collection(
            name=name,
            path=_require_str(spec, "path", where),
            label=str(spec.get("label") or ""),
            badge=spec.get("badge") or None,
            strip_name_suffix=spec.get("strip_name_suffix") or None,
            contributor_regex=regex or None,
            public_url=public_url,
            _compiled=compiled,
        )

    raw_layers = data.get("layers")
    if not isinstance(raw_layers, list) or not raw_layers:
        raise LayersConfigError("layers.json: 'layers' must be a non-empty list")

    layers: list[LayerSpec] = []
    seen: set[str] = set()
    for i, spec in enumerate(raw_layers):
        where = f"layers[{i}]"
        if not isinstance(spec, dict):
            raise LayersConfigError(f"{where}: must be an object")
        layer_id = _require_str(spec, "id", where)
        if not _ID_PATTERN.match(layer_id):
            raise LayersConfigError(f"{where}: id may only use letters, digits, '_' and '-'")
        if layer_id in seen:
            raise LayersConfigError(f"{where}: duplicate layer id '{layer_id}'")
        seen.add(layer_id)
        collection = spec.get("collection")
        manifest = spec.get("manifest")
        if bool(collection) == bool(manifest):
            raise LayersConfigError(f"{where}: give exactly one of 'collection' or 'manifest'")
        if collection and collection not in collections:
            raise LayersConfigError(f"{where}: unknown collection '{collection}'")
        layers.append(
            LayerSpec(
                id=layer_id,
                label=str(spec.get("label") or layer_id),
                description=str(spec.get("description") or ""),
                collection=collection or None,
                manifest=manifest or None,
                default=bool(spec.get("default", False)),
            )
        )

    return LayersConfig(
        collections=collections,
        layers=layers,
        title=str(data.get("title") or "Station layers"),
        website=data.get("website") or None,
        citation=data.get("citation") or None,
    )


def load_layers_config(storage: Storage) -> LayersConfig | None:
    """Load ``catalog/layers.json``; ``None`` if it has not been created yet."""
    if storage.stat(LAYERS_CONFIG_KEY) is None:
        return None
    try:
        data = json.loads(storage.read_bytes(LAYERS_CONFIG_KEY).decode("utf-8"))
    except json.JSONDecodeError as exc:
        raise LayersConfigError(f"{LAYERS_CONFIG_KEY} is not valid JSON: {exc}") from exc
    return parse_layers_config(data)


def read_manifest(storage: Storage, key: str, config: LayersConfig) -> list[tuple[str, str]]:
    """Read a layer manifest: CSV with ``station_id`` and ``collection`` columns."""
    text = storage.read_bytes(key).decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames or not {"station_id", "collection"} <= set(reader.fieldnames):
        raise LayersConfigError(f"{key}: manifest needs 'station_id' and 'collection' columns")
    members: list[tuple[str, str]] = []
    seen: set[str] = set()
    for line_no, row in enumerate(reader, start=2):
        station_id = (row.get("station_id") or "").strip()
        collection = (row.get("collection") or "").strip()
        if not station_id:
            continue
        if collection not in config.collections:
            raise LayersConfigError(f"{key}:{line_no}: unknown collection '{collection}'")
        if not is_valid_station_id(station_id):
            raise LayersConfigError(f"{key}:{line_no}: invalid station id '{station_id}'")
        if station_id in seen:
            continue
        seen.add(station_id)
        members.append((station_id, collection))
    return members


def layer_members(
    storage: Storage, config: LayersConfig, spec: LayerSpec
) -> list[tuple[str, Collection, ObjectInfo | None]]:
    """Every (station_id, collection, object info) belonging to a layer.

    Object info is filled in when the member came from a folder listing and
    is ``None`` for manifest members (the catalog builder stats those).
    """
    if spec.collection:
        collection = config.collections[spec.collection]
        members = []
        for info in storage.list(collection.path):
            station_id = info.key.rsplit("/", 1)[-1]
            if is_valid_station_id(station_id):
                members.append((station_id, collection, info))
        return members
    assert spec.manifest is not None
    return [
        (station_id, config.collections[name], None)
        for station_id, name in read_manifest(storage, spec.manifest, config)
    ]
