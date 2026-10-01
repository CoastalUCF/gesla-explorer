"""Aggregation of a station's hourly table for charting.

Buckets:

* ``hour``  - the hourly table itself (mean, min, max);
* ``day``   - daily min / sample-weighted mean / max;
* ``month`` - monthly min / sample-weighted mean / max;
* ``raw``   - native-resolution observations (read from ``native.parquet``).

Responses are column-oriented (``t``, ``mean``, ``min``, ``max`` arrays),
roughly a third of the size of an array of objects.
"""
from __future__ import annotations

from typing import Any

import pandas as pd

from ..utils.jsonutil import float_list

BUCKETS = ("hour", "day", "month", "raw")
DAILY_DEFAULT_MAX_YEARS = 3.0

_FORMATS = {"hour": "%Y-%m-%dT%H:%M", "day": "%Y-%m-%d", "month": "%Y-%m"}
_FREQ = {"day": "D", "month": "MS"}


def default_bucket(hourly: pd.DataFrame) -> str:
    """Daily for short records, monthly for long ones (keeps first paint light)."""
    if hourly.empty:
        return "day"
    span_years = (hourly.index[-1] - hourly.index[0]).days / 365.25
    return "day" if span_years <= DAILY_DEFAULT_MAX_YEARS else "month"


def slice_time(
    hourly: pd.DataFrame, start: pd.Timestamp | None, end: pd.Timestamp | None
) -> pd.DataFrame:
    if start is None and end is None:
        return hourly
    mask = pd.Series(True, index=hourly.index)
    if start is not None:
        mask &= hourly.index >= start
    if end is not None:
        mask &= hourly.index <= end
    return hourly[mask.to_numpy()]


def estimate_points(
    hourly: pd.DataFrame, bucket: str, start: pd.Timestamp | None, end: pd.Timestamp | None
) -> int:
    """Number of points a request would return, computed cheaply up front."""
    window = slice_time(hourly, start, end)
    if window.empty:
        return 0
    if bucket == "hour":
        return len(window)
    if bucket == "raw":
        return int(window["n"].sum())
    return int(window.index.to_period("D" if bucket == "day" else "M").nunique())


def aggregate(
    hourly: pd.DataFrame,
    bucket: str,
    start: pd.Timestamp | None = None,
    end: pd.Timestamp | None = None,
) -> dict[str, Any]:
    window = slice_time(hourly, start, end)
    if bucket == "hour":
        frame = window[["mean", "min", "max"]]
    else:
        freq = _FREQ[bucket]
        weights = window["n"].astype("float64")
        weighted = (window["mean"] * weights).resample(freq).sum()
        counts = weights.resample(freq).sum()
        frame = pd.DataFrame(
            {
                "mean": weighted / counts,
                "min": window["min"].resample(freq).min(),
                "max": window["max"].resample(freq).max(),
            }
        )[counts > 0]
    return {
        "t": frame.index.strftime(_FORMATS[bucket]).tolist(),
        "mean": float_list(frame["mean"]),
        "min": float_list(frame["min"]),
        "max": float_list(frame["max"]),
    }


def raw_series(series: pd.Series) -> dict[str, Any]:
    return {
        "t": series.index.strftime("%Y-%m-%dT%H:%M:%S").tolist(),
        "v": float_list(series.to_numpy()),
    }
