"""Runtime configuration.

Every setting is read from an environment variable prefixed ``GESLA_``
(plus the standard ``AWS_*`` variables for S3 credentials). For local work,
the same variables can be placed in a ``.env`` file in the project root;
real environment variables always take precedence over ``.env`` values, so a
production deployment never needs the file.

See ``.env.example`` for the full, commented list.
"""
from __future__ import annotations

import os
import platform
from dataclasses import dataclass
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
_SOURCE_ROOT = PACKAGE_DIR.parent.parent

STORAGE_BACKENDS = ("local", "s3")


class ConfigError(ValueError):
    """Raised when an environment variable holds an invalid value."""


def project_root() -> Path:
    """Repository root for a source checkout, otherwise the working directory.

    Relative paths in the configuration (for example the default
    ``GESLA_stations`` data folder) are resolved against this directory.
    """
    if (_SOURCE_ROOT / "pyproject.toml").is_file():
        return _SOURCE_ROOT
    return Path.cwd()


def load_dotenv(path: Path) -> None:
    """Load ``KEY=VALUE`` lines from ``path`` into ``os.environ``.

    Deliberately minimal: blank lines and ``#`` comments are skipped, an
    optional ``export`` prefix and surrounding quotes are stripped, and an
    existing environment variable is never overwritten.
    """
    if not path.is_file():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if key.startswith("export "):
            key = key[len("export "):].strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        if key:
            os.environ.setdefault(key, value)


def _default_cache_dir() -> Path:
    """A per-user cache folder outside the repository.

    Kept out of the project tree on purpose: derived Parquet files are
    regenerable and can reach several GB, so they should never end up in
    version control or a synced (e.g. OneDrive) folder.
    """
    if platform.system() == "Windows":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    else:
        base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "gesla_explorer"


def _get(name: str) -> str | None:
    value = os.environ.get(name)
    if value is None or not value.strip():
        return None
    return value.strip()


def _int(name: str, default: int, minimum: int | None = None) -> int:
    raw = _get(name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer, got {raw!r}") from exc
    if minimum is not None and value < minimum:
        raise ConfigError(f"{name} must be >= {minimum}, got {value}")
    return value


def _float(name: str, default: float, minimum: float | None = None) -> float:
    raw = _get(name)
    if raw is None:
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be a number, got {raw!r}") from exc
    if minimum is not None and value < minimum:
        raise ConfigError(f"{name} must be >= {minimum}, got {value}")
    return value


def _bool(name: str, default: bool) -> bool:
    raw = _get(name)
    if raw is None:
        return default
    return raw.lower() in {"1", "true", "yes", "on"}


def _path(name: str, default: Path) -> Path:
    raw = _get(name)
    path = Path(raw).expanduser() if raw else default
    return path if path.is_absolute() else project_root() / path


@dataclass(frozen=True)
class Settings:
    """Immutable application settings. Build with :meth:`from_env`."""

    env: str = "development"

    # Where station files, catalogs and prebuilt derivatives live.
    storage: str = "local"
    data_dir: Path = Path("GESLA_stations")
    s3_bucket: str | None = None
    s3_prefix: str = ""
    s3_region: str | None = None
    s3_endpoint_url: str | None = None
    presign_expiry_s: int = 3600

    # Local disk cache for derived data (and S3 downloads) plus in-memory caches.
    cache_dir: Path = Path(".")
    cache_max_gb: float = 20.0
    station_cache_items: int = 16
    analysis_cache_items: int = 512

    # Request limits.
    max_bulk_stations: int = 250
    max_bulk_bytes: int = 5 * 1024**3
    max_url_list_stations: int = 10_000
    point_limit: int = 50_000
    zip_compresslevel: int = 6

    # HTTP / deployment.
    cors_origins: tuple[str, ...] = ()
    proxy_fix: bool = False
    host: str = "127.0.0.1"
    port: int = 5000
    log_level: str = "INFO"

    @property
    def is_production(self) -> bool:
        return self.env == "production"

    @property
    def cache_max_bytes(self) -> int:
        return int(self.cache_max_gb * 1024**3)

    @classmethod
    def from_env(cls, load_env_file: bool = True) -> "Settings":
        if load_env_file:
            load_dotenv(project_root() / ".env")

        storage = (_get("GESLA_STORAGE") or "local").lower()
        if storage not in STORAGE_BACKENDS:
            raise ConfigError(f"GESLA_STORAGE must be one of {STORAGE_BACKENDS}, got {storage!r}")
        bucket = _get("GESLA_S3_BUCKET")
        if storage == "s3" and not bucket:
            raise ConfigError("GESLA_S3_BUCKET is required when GESLA_STORAGE=s3")

        prefix = _get("GESLA_S3_PREFIX") or ""
        prefix = prefix.strip("/")
        prefix = f"{prefix}/" if prefix else ""

        origins = tuple(
            o.strip() for o in (_get("GESLA_CORS_ORIGINS") or "").split(",") if o.strip()
        )

        return cls(
            env=(_get("GESLA_ENV") or "development").lower(),
            storage=storage,
            data_dir=_path("GESLA_DATA_DIR", project_root() / "GESLA_stations"),
            s3_bucket=bucket,
            s3_prefix=prefix,
            s3_region=_get("GESLA_S3_REGION") or _get("AWS_REGION") or _get("AWS_DEFAULT_REGION"),
            s3_endpoint_url=_get("GESLA_S3_ENDPOINT_URL"),
            presign_expiry_s=_int("GESLA_PRESIGN_EXPIRY_S", 3600, minimum=60),
            cache_dir=_path("GESLA_CACHE_DIR", _default_cache_dir()),
            cache_max_gb=_float("GESLA_CACHE_MAX_GB", 20.0, minimum=0.0),
            station_cache_items=_int("GESLA_STATION_CACHE_ITEMS", 16, minimum=1),
            analysis_cache_items=_int("GESLA_ANALYSIS_CACHE_ITEMS", 512, minimum=1),
            max_bulk_stations=_int("GESLA_MAX_BULK_STATIONS", 250, minimum=1),
            max_bulk_bytes=int(_float("GESLA_MAX_BULK_GB", 5.0, minimum=0.001) * 1024**3),
            max_url_list_stations=_int("GESLA_MAX_URL_LIST_STATIONS", 10_000, minimum=1),
            point_limit=_int("GESLA_POINT_LIMIT", 50_000, minimum=1000),
            zip_compresslevel=min(9, _int("GESLA_ZIP_COMPRESSLEVEL", 6, minimum=0)),
            cors_origins=origins,
            proxy_fix=_bool("GESLA_PROXY_FIX", False),
            host=_get("GESLA_HOST") or "127.0.0.1",
            port=_int("GESLA_PORT", 5000, minimum=1),
            log_level=(_get("GESLA_LOG_LEVEL") or "INFO").upper(),
        )
