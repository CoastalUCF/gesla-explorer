"""Flask application factory."""
from __future__ import annotations

import logging

from flask import Flask, send_from_directory

from . import __version__
from .api.errors import register_error_handlers
from .api.routes import bp as api_blueprint
from .config import PACKAGE_DIR, Settings
from .data.catalog import load_catalogs
from .data.layers import load_layers_config
from .data.repository import StationRepository
from .services import EXTENSION_KEY, Services
from .storage import create_storage
from .utils.log import configure_logging
from .utils.lru import LRUCache
from .web import init_web

logger = logging.getLogger(__name__)

STATIC_DIR = PACKAGE_DIR / "static"


def create_app(settings: Settings | None = None) -> Flask:
    """Build a fully configured application.

    Loading is fault-tolerant: a missing or invalid ``layers.json`` or
    catalog is logged and the app still starts (showing an empty map with a
    setup hint) rather than failing the deployment.
    """
    settings = settings or Settings.from_env()
    configure_logging(settings.log_level)

    app = Flask(__name__, static_folder=str(STATIC_DIR), static_url_path="/static")
    app.config.update(
        MAX_CONTENT_LENGTH=1024 * 1024,
        SEND_FILE_MAX_AGE_DEFAULT=3600,
    )
    app.json.sort_keys = False
    app.json.compact = True

    storage = create_storage(settings)
    try:
        layers = load_layers_config(storage)
    except Exception:
        logger.exception("Could not load catalog/layers.json from %s", storage.describe())
        layers = None
    if layers is None:
        logger.warning("No layer configuration found in %s (see docs/DATA.md)", storage.describe())
    catalogs = {}
    if layers is not None:
        try:
            catalogs = load_catalogs(storage, layers)
        except Exception:
            logger.exception("Could not load station catalogs")

    repo = StationRepository(
        storage=storage,
        config=layers,
        catalogs=catalogs,
        cache_dir=settings.cache_dir,
        station_cache_items=settings.station_cache_items,
        cache_max_bytes=settings.cache_max_bytes,
    )
    app.extensions[EXTENSION_KEY] = Services(
        settings=settings,
        storage=storage,
        layers=layers,
        catalogs=catalogs,
        repo=repo,
        analysis_cache=LRUCache(settings.analysis_cache_items),
    )

    init_web(app, settings)
    register_error_handlers(app)
    app.register_blueprint(api_blueprint)

    @app.get("/")
    def index():
        response = send_from_directory(STATIC_DIR, "index.html")
        response.headers["Cache-Control"] = "no-cache"
        return response

    logger.info(
        "GESLA Explorer %s ready: %s, %d layer(s), cache at %s",
        __version__, storage.describe(), len(catalogs), settings.cache_dir,
    )
    return app
