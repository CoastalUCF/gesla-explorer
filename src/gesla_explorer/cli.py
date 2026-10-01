"""Command-line interface: ``gesla-explorer <command>`` (or ``python -m gesla_explorer``).

Commands
--------
serve          Run the development web server.
build-catalog  Read station headers and write catalog/<layer>.json files.
build-derived  Precompute the Parquet derivatives of every station (optional;
               without it they are built on first request and cached).
check          Validate configuration and data, and print a summary.
"""
from __future__ import annotations

import argparse
import logging
import os
import sys
import threading
import time
import webbrowser
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

from . import __version__
from .config import ConfigError, Settings
from .utils.log import configure_logging

logger = logging.getLogger("gesla_explorer.cli")


# ------------------------------------------------------------------------- serve
def cmd_serve(settings: Settings, args: argparse.Namespace) -> int:
    from .app import create_app

    host = args.host or settings.host
    port = args.port or settings.port
    app = create_app(settings)
    url = f"http://{'127.0.0.1' if host in ('0.0.0.0', '::') else host}:{port}/"
    if args.open_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    print(f"GESLA Explorer {__version__} running at {url}  (Ctrl+C to stop)")
    # The Flask development server is for local use only; production runs
    # under gunicorn (see docs/DEPLOYMENT.md).
    app.run(host=host, port=port, debug=args.debug, threaded=True, use_reloader=False)
    return 0


# ----------------------------------------------------------------- build-catalog
def cmd_build_catalog(settings: Settings, args: argparse.Namespace) -> int:
    from .data.catalog import build_catalogs
    from .data.layers import LAYERS_CONFIG_KEY, load_layers_config
    from .storage import create_storage

    storage = create_storage(settings)
    config = load_layers_config(storage)
    if config is None:
        print(f"error: {LAYERS_CONFIG_KEY} not found in {storage.describe()} (see docs/DATA.md)",
              file=sys.stderr)
        return 2
    build_catalogs(storage, config, layer_ids=args.layer, workers=args.workers)
    return 0


# ----------------------------------------------------------------- build-derived
_WORKER_STORAGE = None


def _derive_one(settings: Settings, collection_name: str, collection_path: str,
                station_id: str, output: str, force: bool) -> tuple[str, str]:
    """Build one station's derivatives (runs in a worker process)."""
    global _WORKER_STORAGE
    from .data.derived import HOURLY_FILE, NATIVE_FILE, build_derived, is_fresh, read_meta
    from .storage import create_storage

    if _WORKER_STORAGE is None:
        _WORKER_STORAGE = create_storage(settings)
    storage = _WORKER_STORAGE
    key = f"{collection_path.rstrip('/')}/{station_id}"
    info = storage.stat(key)
    if info is None:
        return station_id, "missing"
    folder = Path(output) / collection_name / station_id
    hourly = folder / HOURLY_FILE
    if not force and hourly.is_file() and (folder / NATIVE_FILE).is_file():
        try:
            if is_fresh(read_meta(hourly), info):
                return station_id, "skipped"
        except Exception:
            pass
    with storage.open(key) as stream:
        build_derived(stream, folder, station_id=station_id, source=info)
    return station_id, "built"


def cmd_build_derived(settings: Settings, args: argparse.Namespace) -> int:
    from .data.layers import LAYERS_CONFIG_KEY, layer_members, load_layers_config
    from .storage import create_storage

    storage = create_storage(settings)
    config = load_layers_config(storage)
    if config is None:
        print(f"error: {LAYERS_CONFIG_KEY} not found in {storage.describe()}", file=sys.stderr)
        return 2
    if args.output:
        output = Path(args.output)
    elif settings.storage == "local":
        output = settings.data_dir / "derived"
    else:
        print("error: --output is required with S3 storage; build locally, then upload "
              "the folder to <prefix>derived/ (see docs/DEPLOYMENT.md)", file=sys.stderr)
        return 2

    layer_ids = args.layer or [spec.id for spec in config.layers]
    tasks: dict[tuple[str, str], tuple[str, str]] = {}
    for layer_id in layer_ids:
        spec = config.layer(layer_id)
        if spec is None:
            print(f"error: unknown layer '{layer_id}'", file=sys.stderr)
            return 2
        for station_id, collection, _ in layer_members(storage, config, spec):
            tasks[(collection.name, station_id)] = (collection.name, collection.path)
    todo = sorted(tasks)[: args.limit] if args.limit else sorted(tasks)

    print(f"Building derived data for {len(todo)} station files into {output} "
          f"with {args.workers} worker(s) ...")
    counts = {"built": 0, "skipped": 0, "missing": 0, "failed": 0}
    started = time.time()
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        futures = {
            pool.submit(_derive_one, settings, name, path, sid, str(output), args.force): sid
            for (name, sid), (_, path) in ((k, tasks[k]) for k in todo)
        }
        for done, future in enumerate(as_completed(futures), start=1):
            sid = futures[future]
            try:
                _, status = future.result()
                counts[status] += 1
            except Exception as exc:
                counts["failed"] += 1
                logger.error("Failed to build %s: %s", sid, exc)
            if done % 100 == 0 or done == len(futures):
                rate = done / max(time.time() - started, 1e-6)
                print(f"  {done}/{len(futures)}  " + "  ".join(f"{k}={v}" for k, v in counts.items())
                      + f"  ({rate:.1f}/s)")
    return 1 if counts["failed"] else 0


# ------------------------------------------------------------------------ check
def cmd_check(settings: Settings, args: argparse.Namespace) -> int:
    from .data.catalog import load_catalogs
    from .data.layers import load_layers_config
    from .storage import create_storage

    ok = True
    print(f"GESLA Explorer {__version__}")
    print(f"  environment : {settings.env}")
    storage = create_storage(settings)
    print(f"  storage     : {storage.describe()}")
    print(f"  cache dir   : {settings.cache_dir} (budget {settings.cache_max_gb:g} GB)")
    try:
        settings.cache_dir.mkdir(parents=True, exist_ok=True)
        probe = settings.cache_dir / ".write_test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError as exc:
        ok = False
        print(f"  ! cache dir is not writable: {exc}")

    try:
        config = load_layers_config(storage)
    except Exception as exc:
        print(f"  ! catalog/layers.json is invalid: {exc}")
        return 1
    if config is None:
        print("  ! catalog/layers.json not found (see docs/DATA.md)")
        return 1
    print(f"  collections : {', '.join(f'{c.name} -> {c.path}' for c in config.collections.values())}")
    catalogs = load_catalogs(storage, config)
    for spec in config.layers:
        catalog = catalogs.get(spec.id)
        if catalog is None:
            ok = False
            print(f"  ! layer '{spec.id}': no catalog (run: gesla-explorer build-catalog)")
        else:
            print(f"  layer '{spec.id}': {len(catalog)} stations, "
                  f"{catalog.total_bytes / 1024**3:.1f} GB, built {catalog.built_at}")
    for collection in config.collections.values():
        sample = next(iter(storage.list(collection.path)), None)
        if sample is None:
            ok = False
            print(f"  ! collection '{collection.name}' has no readable files at {collection.path}")
    print("OK" if ok else "Problems found (see above).")
    return 0 if ok else 1


# ------------------------------------------------------------------------- main
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="gesla-explorer", description=__doc__.split("\n")[0])
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("serve", help="run the development web server")
    p.add_argument("--host", help="bind address (default GESLA_HOST or 127.0.0.1)")
    p.add_argument("--port", type=int, help="port (default GESLA_PORT or 5000)")
    p.add_argument("--debug", action="store_true", help="Flask debug mode (never in production)")
    p.add_argument("--open-browser", action="store_true", help="open the app in a browser")
    p.set_defaults(func=cmd_serve)

    p = sub.add_parser("build-catalog", help="build layer catalogs from station headers")
    p.add_argument("--layer", action="append", help="only this layer (repeatable)")
    p.add_argument("--workers", type=int, default=16, help="parallel header reads (default 16)")
    p.set_defaults(func=cmd_build_catalog)

    p = sub.add_parser("build-derived", help="precompute Parquet derivatives for all stations")
    p.add_argument("--layer", action="append", help="only stations of this layer (repeatable)")
    p.add_argument("--output", help="output folder (default: <data dir>/derived)")
    p.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    p.add_argument("--force", action="store_true", help="rebuild even if up to date")
    p.add_argument("--limit", type=int, help="only the first N stations (for trials)")
    p.set_defaults(func=cmd_build_derived)

    p = sub.add_parser("check", help="validate configuration and data")
    p.set_defaults(func=cmd_check)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        settings = Settings.from_env()
    except ConfigError as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return 2
    configure_logging(settings.log_level)
    return args.func(settings, args)


if __name__ == "__main__":
    raise SystemExit(main())
