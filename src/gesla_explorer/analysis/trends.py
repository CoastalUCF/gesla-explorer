"""Linear trends of annual statistics.

Two estimators are reported for every trend:

* **Ordinary least squares** with a 95 % confidence interval from the
  t-distribution (``n - 2`` degrees of freedom) and the p-value of the
  slope. This is the headline value and the plotted line.
* **Theil-Sen** (median of pairwise slopes) with its 95 % interval, which
  is robust to outlying years and a useful cross-check.

Neither estimator accounts for serial correlation, vertical land motion,
datum changes or instrument changes, so trends are indicative.
"""
from __future__ import annotations

from typing import Any

import numpy as np
from scipy import stats

MIN_TREND_YEARS = 5

TREND_CAVEAT = (
    "Linear fit to annual values of complete years in the analysis period. Serial "
    "correlation, vertical land motion and datum or instrument changes are not "
    "accounted for, so the value is indicative."
)


def linear_trend(years: np.ndarray, values: np.ndarray, confidence: float = 0.95) -> dict[str, Any] | None:
    """Trend of ``values`` (metres) against ``years``; ``None`` if too few points."""
    x = np.asarray(years, dtype="float64")
    y = np.asarray(values, dtype="float64")
    keep = np.isfinite(x) & np.isfinite(y)
    x, y = x[keep], y[keep]
    n = int(x.size)
    if n < MIN_TREND_YEARS or np.ptp(x) == 0:
        return None

    fit = stats.linregress(x, y)
    t_crit = float(stats.t.ppf(0.5 + confidence / 2.0, n - 2))
    half_width = t_crit * fit.stderr
    sen = stats.theilslopes(y, x, confidence)

    x0, x1 = float(x.min()), float(x.max())
    return {
        "n_years": n,
        "first_year": int(x0),
        "last_year": int(x1),
        "slope_mm_per_year": round(fit.slope * 1000.0, 3),
        "ci_low_mm_per_year": round((fit.slope - half_width) * 1000.0, 3),
        "ci_high_mm_per_year": round((fit.slope + half_width) * 1000.0, 3),
        "stderr_mm_per_year": round(fit.stderr * 1000.0, 3),
        "p_value": float(fit.pvalue),
        "r_squared": round(float(fit.rvalue**2), 4),
        "intercept_m": float(fit.intercept),
        "line": {
            "x": [x0, x1],
            "y": [float(fit.intercept + fit.slope * x0), float(fit.intercept + fit.slope * x1)],
        },
        "theil_sen": {
            "slope_mm_per_year": round(float(sen.slope) * 1000.0, 3),
            "ci_low_mm_per_year": round(float(sen.low_slope) * 1000.0, 3),
            "ci_high_mm_per_year": round(float(sen.high_slope) * 1000.0, 3),
        },
        "confidence": confidence,
    }
