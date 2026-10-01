"""Derived-data building, preprocessing, chart aggregation and the full report."""
import json

import pytest
from conftest import ALPHA, BETA, TREND_MM_PER_YEAR

from gesla_explorer.analysis.params import AnalysisParams, ParameterError
from gesla_explorer.analysis.report import run_analysis
from gesla_explorer.analysis.timeseries import aggregate, default_bucket, estimate_points
from gesla_explorer.data.derived import build_derived, load_hourly, read_native
from gesla_explorer.storage import LocalStorage
from gesla_explorer.utils.jsonutil import to_jsonable


@pytest.fixture(scope="module")
def derived(data_root, tmp_path_factory):
    storage = LocalStorage(data_root)
    out = {}
    for station_id in (ALPHA, BETA):
        key = f"stations/{station_id}"
        folder = tmp_path_factory.mktemp(station_id)
        with storage.open(key) as stream:
            build_derived(stream, folder, station_id=station_id, source=storage.stat(key))
        out[station_id] = (folder, *load_hourly(folder / "hourly.parquet"))
    return out


def test_derived_metadata(derived):
    _, hourly, meta = derived[ALPHA]
    assert meta["interval_seconds"] == 3600
    assert meta["total_rows"] == meta["usable_rows"] + meta["qc_flag_counts"]["5"]
    assert 0.97 < meta["usable_rows"] / meta["total_rows"] < 0.99
    assert meta["first_usable"].startswith("2005-01-01")
    assert len(hourly) == meta["usable_rows"]  # hourly data: one sample per hour

    _, hourly_beta, meta_beta = derived[BETA]
    assert meta_beta["interval_seconds"] == 900
    assert hourly_beta["n"].max() == 4
    assert (hourly_beta["max"] >= hourly_beta["mean"]).all()


def test_native_window(derived):
    folder, _, _ = derived[BETA]
    import pandas as pd

    series = read_native(folder / "native.parquet", pd.Timestamp("2019-06-01"), pd.Timestamp("2019-06-02"))
    assert 80 <= len(series) <= 97  # 15-minute data, ~2% gaps, inclusive bounds
    assert series.index.min() >= pd.Timestamp("2019-06-01")


def test_chart_aggregation(derived):
    _, hourly, _ = derived[ALPHA]
    assert default_bucket(hourly) == "month"
    monthly = aggregate(hourly, "month")
    assert len(monthly["t"]) == 15 * 12
    assert monthly["t"][0] == "2005-01"
    assert all(lo <= m <= hi for lo, m, hi in zip(monthly["min"], monthly["mean"], monthly["max"]))
    assert estimate_points(hourly, "hour", None, None) == len(hourly)
    assert estimate_points(hourly, "day", None, None) == len(aggregate(hourly, "day")["t"])

    _, hourly_beta, _ = derived[BETA]
    assert default_bucket(hourly_beta) == "day"


def test_full_report_is_complete_and_json_safe(derived):
    _, hourly, meta = derived[ALPHA]
    result = run_analysis(hourly, meta, AnalysisParams())
    json.dumps(to_jsonable(result), allow_nan=False)

    assert result["period"]["start_year"] == 2005 and result["period"]["end_year"] == 2019
    assert result["period"]["n_complete_years"] == 15
    assert result["extremes"]["gev_bm"]["ok"], result["extremes"]["gev_bm"].get("reason")
    assert result["extremes"]["gpd_pot"]["ok"], result["extremes"]["gpd_pot"].get("reason")
    msl = result["trends"]["msl"]
    assert msl["slope_mm_per_year"] == pytest.approx(TREND_MM_PER_YEAR, abs=1.5)
    for method in ("gev", "gpd"):
        levels = [row[method]["level"] for row in result["return_levels"]]
        assert levels == sorted(levels)
    assert result["summary"]["mean_daily_range_m"] > 1.5  # synthetic tide amplitude ~1.3 m


def test_period_and_reference_options(derived):
    _, hourly, meta = derived[ALPHA]
    result = run_analysis(hourly, meta, AnalysisParams(start_year=2010, demean="period"))
    assert result["period"]["start_year"] == 2010
    assert result["trends"]["msl"]["first_year"] == 2010
    assert result["reference"]["offset_m"] == pytest.approx(2.0, abs=0.1)
    assert abs(result["summary"]["mean_m"]) < 1e-6

    annual = run_analysis(hourly, meta, AnalysisParams(demean="annual"))
    # Removing each year's mean removes the imposed sea-level trend from the maxima ...
    assert abs(annual["trends"]["annual_max"]["slope_mm_per_year"]) < 15
    # ... while the mean-sea-level trend is always computed on datum values.
    assert annual["trends"]["msl"]["slope_mm_per_year"] == pytest.approx(TREND_MM_PER_YEAR, abs=1.5)


def test_completeness_threshold_excludes_years(derived):
    _, hourly, meta = derived[ALPHA]
    result = run_analysis(hourly, meta, AnalysisParams(min_completeness=100.0))
    assert result["period"]["n_complete_years"] == 0
    assert not result["extremes"]["gev_bm"]["ok"]
    assert any("completeness" in w for w in result["warnings"])


@pytest.mark.parametrize("args", [
    {"demean": "median"},
    {"pot_percentile": "50"},
    {"decluster_hours": "0"},
    {"start_year": "2010", "end_year": "2000"},
    {"start_year": "abc"},
])
def test_parameter_validation(args):
    with pytest.raises(ParameterError):
        AnalysisParams.from_query(args)
