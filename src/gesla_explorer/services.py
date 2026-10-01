"""The long-lived objects shared by all requests of one app instance."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from flask import current_app

from .config import Settings
from .data.catalog import LayerCatalog
from .data.layers import LayersConfig
from .data.repository import StationRepository
from .storage import Storage
from .utils.lru import LRUCache

EXTENSION_KEY = "gesla_explorer"


@dataclass
class Services:
    settings: Settings
    storage: Storage
    layers: LayersConfig | None
    catalogs: dict[str, LayerCatalog]
    repo: StationRepository
    analysis_cache: LRUCache[tuple, dict[str, Any]]


def services() -> Services:
    """The :class:`Services` of the current Flask app."""
    return current_app.extensions[EXTENSION_KEY]
