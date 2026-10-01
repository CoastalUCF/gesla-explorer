"""Preparing a station's hourly table for trend and extreme-value analysis.

Steps, in order:

1. **Per-year completeness** over the whole record. A year's completeness
   is the share of its expected samples that are present, where the
   expected count follows the station's native sampling interval (hourly
   coverage for sub-hourly or hourly records, fewer slots for coarser
   ones). Partial first/last years therefore count as incomplete.
2. **Analysis period**: ``start_year``..``end_year`` (default: full record).
3. **Reference level** (``demean``): none, period mean removed, or each
   calendar year's mean removed.
4. The **analysis sample** is every hourly row inside the period that
   belongs to a year meeting the completeness threshold. Both extreme-value
   methods and the trends use only those years.

Detiding (planned)
------------------
Removing the astronomical tide (e.g. a yearly harmonic analysis) would
slot in between steps 2 and 3, producing a non-tidal residual on which the
same trend and extreme-value code runs unchanged. It is intentionally not
computed on request: it should run as a background job per station, with
the residual stored as another derived Parquet file next to
``hourly.parquet`` so it is paid for once.
"""
from __future__ import annotations

import calendar
from dataclasses import dataclass

import numpy as np
import pandas as pd

from .params import AnalysisParams

HOURS_PER_MEAN_YEAR = 365.25 * 24.0

REFERENCE_LABELS = {
    "none": "Station datum",
    "period": "Analysis-period mean removed",
    "annual": "Annual means removed",
}


@dataclass
class PreparedSeries:
    params: AnalysisParams
    start_year: int
    end_year: int
    interval_hours: float
    reference_offset: float | None
    hourly: pd.DataFrame          # full record, reference level applied
    years: pd.DataFrame           # one row per calendar year of the record
    sample: pd.DataFrame          # complete years inside the period
    effective_years: float        # hours of data in the sample / mean year length

    @property
    def complete_years(self) -> pd.DataFrame:
        return self.years[self.years["complete"] & self.years["in_period"]]


def _hours_in_year(year: int) -> int:
    return 8784 if calendar.isleap(year) else 8760


def empty_years_frame() -> pd.DataFrame:
    return pd.DataFrame(
        columns=[
            "hours", "expected", "completeness", "complete", "in_period",
            "mean_raw", "mean", "max", "max_time",
        ]
    )


def prepare(hourly: pd.DataFrame, interval_seconds: int | None, params: AnalysisParams) -> PreparedSeries:
    if hourly.empty:
        raise ValueError("this station has no usable observations")

    interval_hours = max(1.0, (interval_seconds or 3600) / 3600.0)
    year_of_row = hourly.index.year
    first_year, last_year = int(year_of_row.min()), int(year_of_row.max())

    start_year = max(params.start_year or first_year, first_year)
    end_year = min(params.end_year or last_year, last_year)
    if start_year > end_year:
        raise ValueError(
            f"the analysis period {params.start_year}-{params.end_year} does not overlap "
            f"the record ({first_year}-{last_year})"
        )

    grouped = hourly.groupby(year_of_row)
    years = pd.DataFrame({"hours": grouped.size(), "mean_raw": grouped["mean"].mean()})
    years.index = years.index.astype(int)
    years["expected"] = [_hours_in_year(y) / interval_hours for y in years.index]
    years["completeness"] = np.minimum(100.0, 100.0 * years["hours"] / years["expected"])
    years["complete"] = years["completeness"] >= params.min_completeness
    years["in_period"] = (years.index >= start_year) & (years.index <= end_year)

    # Reference level.
    offset: float | None = None
    shifted = hourly.copy()
    cols = ["mean", "min", "max"]
    in_period_rows = (year_of_row >= start_year) & (year_of_row <= end_year)
    if params.demean == "period":
        offset = float(hourly.loc[in_period_rows, "mean"].mean())
        shifted[cols] = hourly[cols] - offset
    elif params.demean == "annual":
        per_row_mean = years["mean_raw"].reindex(year_of_row).to_numpy()
        shifted[cols] = hourly[cols].to_numpy() - per_row_mean[:, None]

    shifted_grouped = shifted.groupby(year_of_row)
    years["mean"] = shifted_grouped["mean"].mean().to_numpy()
    years["max"] = shifted_grouped["max"].max().to_numpy()
    years["max_time"] = shifted_grouped["max"].idxmax().to_numpy()

    complete_years = years.index[years["complete"] & years["in_period"]]
    sample = shifted[np.isin(year_of_row, complete_years)]
    effective_years = float(len(sample)) * interval_hours / HOURS_PER_MEAN_YEAR

    return PreparedSeries(
        params=params,
        start_year=start_year,
        end_year=end_year,
        interval_hours=interval_hours,
        reference_offset=offset,
        hourly=shifted,
        years=years,
        sample=sample,
        effective_years=effective_years,
    )
