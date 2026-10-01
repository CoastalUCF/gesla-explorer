"""Shared fixtures: a small synthetic data folder in the real on-disk layout.

The synthetic stations look like tide-gauge records (two tidal constituents,
a seasonal cycle, a linear trend, storm surges and random gaps), so the
statistics code is exercised on realistic shapes without shipping data.
"""
from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from gesla_explorer.config import Settings
from gesla_explorer.data.catalog import build_catalogs
from gesla_explorer.data.layers import load_layers_config
from gesla_explorer.storage import LocalStorage

ALPHA = "alpha-001-tst-test"
BETA = "beta-002-tst-test"
GAMMA = "gamma-003-tst-test"
ALPHA_MERGED = f"{ALPHA}_AUTO"

TREND_MM_PER_YEAR = 3.0


def _header(site_name: str, code: str, contributor: str, lat: float, lon: float,
            start: pd.Timestamp, end: pd.Timestamp) -> list[str]:
    return [
        "# FORMAT VERSION 5.0 Web: https://example.org Email: test@example.org",
        f"# SITE NAME {site_name}",
        f"# SITE CODE {code}",
        "# COUNTRY TST",
        f"# CONTRIBUTOR {contributor}",
        "# CONTRIBUTOR WEBSITE ",
        "# CONTRIBUTOR CONTACT ",
        "# ORGINATOR Test Agency",
        f"# LATITUDE      {lat:.8f}",
        f"# LONGITUDE     {lon:.8f}",
        "# COORDINATE SYSTEM WGS84",
        f"# START DATE/TIME {start:%Y/%m/%d %H:%M:%S}",
        f"# END DATE/TIME {end:%Y/%m/%d %H:%M:%S}",
        f"# NUMBER OF YEARS {int(round((end - start).days / 365.25))}",
        "# TIME ZONE HOURS 0",
        "# DATUM INFORMATION Chart datum",
        "# INSTRUMENT synthetic",
        "# PRECISION 0.001 (m)",
        "# NULL VALUE -99.9999",
        "# GAUGE TYPE Coastal",
        "# OVERALL RECORD QUALITY No obvious issues",
        "# ",
        "# NOTE Synthetic record for automated tests",
        "# COLUMN 1 Date yyyy/mm/dd",
        "# COLUMN 2 Time hh:mm:ss",
        "# COLUMN 3 Observed sea level (m)",
        "# COLUMN 4 Observed sea level QC flag",
        "# COLUMN 5 Use-in-analysis flag (1 = use, 0 = do not use)",
        "# ",
    ]


def synthetic_levels(times: pd.DatetimeIndex, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    hours = (times - times[0]).total_seconds().to_numpy() / 3600.0
    years = hours / (365.25 * 24.0)
    tide = 1.0 * np.sin(2 * np.pi * hours / 12.42) + 0.3 * np.sin(2 * np.pi * hours / 12.0 + 1.0)
    seasonal = 0.1 * np.sin(2 * np.pi * years)
    trend = TREND_MM_PER_YEAR / 1000.0 * years
    surge = np.zeros(times.size)
    n_storms = max(1, int(6 * years[-1]))
    centres = rng.uniform(0, hours[-1], n_storms)
    magnitudes = np.clip(rng.gumbel(0.35, 0.15, n_storms), 0.0, None)
    for centre, magnitude in zip(centres, magnitudes):
        lo, hi = np.searchsorted(hours, [centre - 48, centre + 48])
        surge[lo:hi] += magnitude * np.exp(-0.5 * ((hours[lo:hi] - centre) / 8.0) ** 2)
    noise = rng.normal(0.0, 0.03, times.size)
    return 2.0 + tide + seasonal + trend + surge + noise


def write_station(path: Path, *, site_name: str, code: str, contributor: str, lat: float,
                  lon: float, start: str, end: str, freq: str, seed: int,
                  missing_fraction: float = 0.02) -> None:
    times = pd.date_range(start, end, freq=freq, inclusive="left")
    levels = synthetic_levels(times, seed)
    rng = np.random.default_rng(seed + 1)
    missing = rng.random(times.size) < missing_fraction
    qc = np.where(missing, 5, 1)
    use = np.where(missing, 0, 1)
    levels = np.where(missing, -99.9999, levels)
    dates = times.strftime("%Y/%m/%d")
    clock = times.strftime("%H:%M:%S")
    rows = [f"{d} {c} {v:.4f} {q} {u}" for d, c, v, q, u in zip(dates, clock, levels, qc, use)]
    header = _header(site_name, code, contributor, lat, lon, times[0], times[-1])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(header + rows) + "\n", encoding="utf-8")


def build_dataset(root: Path) -> Path:
    stations = root / "stations"
    write_station(stations / ALPHA, site_name="Alpha", code="ALP", contributor="Test Agency",
                  lat=10.0, lon=20.0, start="2005-01-01", end="2020-01-01", freq="h", seed=1)
    write_station(stations / BETA, site_name="Beta", code="BET", contributor="Other Agency",
                  lat=-33.9, lon=151.2, start="2018-01-01", end="2021-01-01", freq="15min", seed=2)
    write_station(stations / GAMMA, site_name="Gamma", code="GAM", contributor="Test Agency",
                  lat=10.0, lon=20.0, start="2019-01-01", end="2021-01-01", freq="h", seed=3)

    merged_text = (stations / ALPHA).read_text(encoding="utf-8")
    merged_text = merged_text.replace("# SITE NAME Alpha", "# SITE NAME Alpha_AUTO").replace(
        "# CONTRIBUTOR Test Agency",
        f"# CONTRIBUTOR Merge step, 2 records; primary/anchor source: Test Agency ({ALPHA})",
    )
    (root / "merged").mkdir(parents=True, exist_ok=True)
    (root / "merged" / ALPHA_MERGED).write_text(merged_text, encoding="utf-8")

    (root / "manifests").mkdir(parents=True, exist_ok=True)
    (root / "manifests" / "dedup.csv").write_text(
        f"station_id,collection\n{ALPHA_MERGED},merged\n{BETA},main\n", encoding="utf-8"
    )
    layers = {
        "schema_version": 1,
        "title": "Test data",
        "website": "https://example.org",
        "citation": "Test citation.",
        "collections": {
            "main": {"path": "stations"},
            "merged": {
                "path": "merged",
                "badge": "Merged record",
                "strip_name_suffix": "_AUTO",
                "contributor_regex": r"anchor source: (.+?) \(",
            },
        },
        "layers": [
            {"id": "all", "label": "All records", "collection": "main", "default": True},
            {"id": "dedup", "label": "Deduplicated", "manifest": "manifests/dedup.csv"},
        ],
    }
    (root / "catalog").mkdir(parents=True, exist_ok=True)
    (root / "catalog" / "layers.json").write_text(json.dumps(layers, indent=2), encoding="utf-8")
    return root


@pytest.fixture(scope="session")
def data_root(tmp_path_factory) -> Path:
    root = build_dataset(tmp_path_factory.mktemp("GESLA_stations"))
    storage = LocalStorage(root)
    build_catalogs(storage, load_layers_config(storage), workers=4, log=lambda _msg: None)
    return root


def make_settings(data_root: Path, cache_dir: Path, **overrides) -> Settings:
    base = Settings(storage="local", data_dir=data_root, cache_dir=cache_dir, cache_max_gb=1.0)
    return dataclasses.replace(base, **overrides)


@pytest.fixture
def settings(data_root: Path, tmp_path: Path) -> Settings:
    return make_settings(data_root, tmp_path / "cache")


@pytest.fixture
def app(settings: Settings):
    from gesla_explorer.app import create_app

    application = create_app(settings)
    application.config.update(TESTING=True)
    return application


@pytest.fixture
def client(app):
    return app.test_client()
