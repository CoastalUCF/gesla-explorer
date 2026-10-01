"""The full statistical report for one station.

:func:`run_analysis` is deterministic for a given station version and
parameter set, so the API caches its result (in memory, and via HTTP cache
headers so a CDN can serve repeat requests without reaching the server).
"""
from __future__ import annotations

import math
from typing import Any

import pandas as pd

from ..utils.jsonutil import float_list
from .extremes import EXTRAPOLATION_FACTOR, block_maxima_gev, peaks_over_threshold_gpd
from .params import AnalysisParams
from .preprocess import REFERENCE_LABELS, prepare
from .trends import TREND_CAVEAT, linear_trend

METHODS_NOTE = (
    "Values are in metres. Trends are least-squares fits to annual values of years that meet "
    "the completeness threshold. Block maxima: a GEV distribution fitted by maximum likelihood "
    "to annual maxima. Peaks over threshold: hourly maxima above a percentile threshold are "
    "declustered into independent events and a generalised Pareto distribution is fitted to "
    "the excesses. Confidence intervals (95%) use the delta method and are optimistic for "
    "return periods far beyond the record length."
)


def mean_daily_range(hourly: pd.DataFrame, interval_hours: float) -> float | None:
    """Mean of (daily max - daily min) over days with at least half a day of data."""
    if hourly.empty:
        return None
    daily = hourly.resample("D").agg({"max": "max", "min": "min", "n": "count"})
    min_rows = max(2, math.ceil(12.0 / interval_hours))
    daily = daily[daily["n"] >= min_rows]
    if daily.empty:
        return None
    return float((daily["max"] - daily["min"]).mean())


def _iso(value: Any) -> str | None:
    return None if value is None or pd.isna(value) else pd.Timestamp(value).isoformat()


def record_summary(meta: dict[str, Any]) -> dict[str, Any]:
    """Whole-record facts from the derived-data metadata."""
    total = int(meta.get("total_rows") or 0)
    usable = int(meta.get("usable_rows") or 0)
    interval = meta.get("interval_seconds")
    return {
        "total_rows": total,
        "usable_rows": usable,
        "usable_pct": round(100.0 * usable / total, 2) if total else 0.0,
        "interval_minutes": round(interval / 60.0, 3) if interval else None,
        "first_usable": meta.get("first_usable"),
        "last_usable": meta.get("last_usable"),
        "qc_flag_counts": meta.get("qc_flag_counts", {}),
    }


def run_analysis(hourly: pd.DataFrame, meta: dict[str, Any], params: AnalysisParams) -> dict[str, Any]:
    prepared = prepare(hourly, meta.get("interval_seconds"), params)
    years = prepared.years
    complete = prepared.complete_years
    periods = list(params.return_periods)

    row_years = prepared.hourly.index.year
    in_period = (row_years >= prepared.start_year) & (row_years <= prepared.end_year)
    period_hourly = prepared.hourly[in_period]
    n_period_years = int(years["in_period"].sum())
    n_complete = int(len(complete))

    msl_trend = linear_trend(complete.index.to_numpy(), complete["mean_raw"].to_numpy())
    max_trend = linear_trend(complete.index.to_numpy(), complete["max"].to_numpy())

    gev = block_maxima_gev(
        complete["max"].to_numpy(),
        complete.index.to_numpy(),
        complete["max_time"].tolist(),
        periods,
    )
    gpd = peaks_over_threshold_gpd(
        prepared.sample.index.to_numpy(),
        prepared.sample["max"].to_numpy(),
        prepared.effective_years,
        params.pot_percentile,
        params.decluster_hours,
        periods,
    )

    table = []
    for i, period in enumerate(periods):
        table.append({
            "period": period,
            "gev": gev["return_levels"][i] if gev.get("ok") else None,
            "gpd": gpd["return_levels"][i] if gpd.get("ok") else None,
        })

    warnings: list[str] = []
    excluded = n_period_years - n_complete
    if excluded > 0:
        warnings.append(
            f"{excluded} of {n_period_years} years in the analysis period fall below the "
            f"{params.min_completeness:g}% completeness threshold and are excluded from trends "
            "and extreme-value fits."
        )
    if 0 < n_complete < 20:
        warnings.append(
            f"Only {n_complete} complete years are available: return levels beyond about "
            f"{int(EXTRAPOLATION_FACTOR * n_complete)} years are strong extrapolations."
        )
    for label, result in (("GEV", gev), ("GPD", gpd)):
        if result.get("ok") and result.get("shape_at_bound"):
            warnings.append(
                f"The {label} shape parameter reached its bound ({result['parameters']['shape']['value']:.2f}); "
                "the fit may be unreliable."
            )
        if result.get("ok") and not result.get("covariance_available"):
            warnings.append(f"{label} confidence intervals could not be estimated for this sample.")

    max_time = period_hourly["max"].idxmax() if not period_hourly.empty else None
    min_time = period_hourly["min"].idxmin() if not period_hourly.empty else None
    return {
        "params": {**params.to_dict(), "start_year": prepared.start_year, "end_year": prepared.end_year},
        "reference": {
            "demean": params.demean,
            "label": REFERENCE_LABELS[params.demean],
            "offset_m": prepared.reference_offset,
        },
        "record": record_summary(meta),
        "period": {
            "start_year": prepared.start_year,
            "end_year": prepared.end_year,
            "n_years": n_period_years,
            "n_complete_years": n_complete,
            "effective_years": round(prepared.effective_years, 3),
        },
        "summary": {
            "mean_m": float(period_hourly["mean"].mean()) if not period_hourly.empty else None,
            "max_m": float(period_hourly["max"].max()) if not period_hourly.empty else None,
            "max_time": _iso(max_time),
            "min_m": float(period_hourly["min"].min()) if not period_hourly.empty else None,
            "min_time": _iso(min_time),
            "mean_daily_range_m": mean_daily_range(period_hourly, prepared.interval_hours),
        },
        "annual": {
            "year": [int(y) for y in years.index],
            "mean_raw": float_list(years["mean_raw"]),
            "max": float_list(years["max"]),
            "max_time": [_iso(t) for t in years["max_time"]],
            "completeness": float_list(years["completeness"], 1),
            "complete": [bool(v) for v in years["complete"]],
            "in_period": [bool(v) for v in years["in_period"]],
        },
        "trends": {
            "msl": msl_trend,
            "annual_max": max_trend,
            "caveat": TREND_CAVEAT,
        },
        "extremes": {"gev_bm": gev, "gpd_pot": gpd},
        "return_levels": table,
        "warnings": warnings,
        "methods_note": METHODS_NOTE,
    }
