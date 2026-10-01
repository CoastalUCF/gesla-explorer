"""Extreme-value analysis: block maxima / GEV and peaks over threshold / GPD.

Conventions follow Coles (2001), *An Introduction to Statistical Modeling of
Extreme Values*, Springer. In particular the shape parameter ``xi`` has the
sign used in most of the sea-level literature: ``xi < 0`` is a bounded
(Weibull-type) tail, ``xi = 0`` the Gumbel/exponential limit and ``xi > 0``
a heavy tail. (SciPy's ``genextreme`` uses the opposite sign, ``c = -xi``.)

Fitting is by maximum likelihood, with ``log(scale)`` optimised to keep the
scale positive and ``xi`` bounded to ``[-0.5, 0.5]``; outside that range the
maximum-likelihood estimator loses its usual regularity (Coles 2001, §3.3.2)
and sea-level extremes essentially never require it. Several starting
values are tried and the best optimum kept.

Standard errors come from the inverse of the observed information matrix
(numerical Hessian of the negative log-likelihood), and return-level
confidence intervals from the delta method. Delta-method intervals are
symmetric and become optimistic far beyond the record length; results are
flagged as extrapolated when the return period exceeds four times the
number of years of data.
"""
from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd
from scipy.optimize import minimize

XI_BOUNDS = (-0.5, 0.5)
_XI_ZERO = 1e-8
_EULER_GAMMA = 0.5772156649015329
_Z95 = 1.959963984540054

MIN_BLOCKS = 10
MIN_PEAKS = 20
EXTRAPOLATION_FACTOR = 4.0
CURVE_POINTS = 60
CURVE_MAX_PERIOD = 2000.0


@dataclass
class Fit:
    """Maximum-likelihood fit result."""

    names: tuple[str, ...]
    values: np.ndarray
    cov: np.ndarray | None
    nll: float
    n: int
    converged: bool
    shape_at_bound: bool

    def param(self, name: str) -> float:
        return float(self.values[self.names.index(name)])

    def se(self, name: str) -> float | None:
        if self.cov is None:
            return None
        i = self.names.index(name)
        return float(math.sqrt(self.cov[i, i]))

    def describe(self) -> dict[str, dict[str, float | None]]:
        return {name: {"value": self.param(name), "se": self.se(name)} for name in self.names}


# ---------------------------------------------------------------------------
# Likelihoods
# ---------------------------------------------------------------------------
def gev_nll(params: Sequence[float], x: np.ndarray) -> float:
    """Negative log-likelihood of the GEV(location, scale, shape) for sample ``x``."""
    mu, sigma, xi = params
    if not (sigma > 0 and math.isfinite(sigma)):
        return math.inf
    z = (x - mu) / sigma
    n = x.size
    if abs(xi) < _XI_ZERO:
        return float(n * math.log(sigma) + z.sum() + np.exp(-z).sum())
    t = 1.0 + xi * z
    if np.any(t <= 0):
        return math.inf
    log_t = np.log(t)
    return float(n * math.log(sigma) + (1.0 + 1.0 / xi) * log_t.sum() + np.exp(-log_t / xi).sum())


def gpd_nll(params: Sequence[float], y: np.ndarray) -> float:
    """Negative log-likelihood of the GPD(scale, shape) for threshold excesses ``y``."""
    sigma, xi = params
    if not (sigma > 0 and math.isfinite(sigma)):
        return math.inf
    k = y.size
    if abs(xi) < _XI_ZERO:
        return float(k * math.log(sigma) + y.sum() / sigma)
    t = 1.0 + xi * y / sigma
    if np.any(t <= 0):
        return math.inf
    return float(k * math.log(sigma) + (1.0 + 1.0 / xi) * np.log(t).sum())


# ---------------------------------------------------------------------------
# Numerical helpers
# ---------------------------------------------------------------------------
def _hessian(f: Callable[[np.ndarray], float], x: np.ndarray, steps: np.ndarray) -> np.ndarray:
    n = x.size
    h = np.zeros((n, n))
    f0 = f(x)
    for i in range(n):
        ei = np.zeros(n)
        ei[i] = steps[i]
        h[i, i] = (f(x + ei) - 2.0 * f0 + f(x - ei)) / steps[i] ** 2
        for j in range(i + 1, n):
            ej = np.zeros(n)
            ej[j] = steps[j]
            h[i, j] = h[j, i] = (
                f(x + ei + ej) - f(x + ei - ej) - f(x - ei + ej) + f(x - ei - ej)
            ) / (4.0 * steps[i] * steps[j])
    return h


def _covariance(f: Callable[[np.ndarray], float], x: np.ndarray, steps: np.ndarray) -> np.ndarray | None:
    """Inverse observed information, or ``None`` when it is not usable."""
    h = _hessian(f, x, steps)
    if not np.all(np.isfinite(h)):
        return None
    try:
        cov = np.linalg.inv(h)
    except np.linalg.LinAlgError:
        return None
    cov = (cov + cov.T) / 2.0
    if not np.all(np.isfinite(cov)) or np.any(np.diag(cov) <= 0):
        return None
    return cov


def _gradient(f: Callable[[np.ndarray], float], x: np.ndarray, steps: np.ndarray) -> np.ndarray:
    grad = np.empty(x.size)
    for i in range(x.size):
        e = np.zeros(x.size)
        e[i] = steps[i]
        grad[i] = (f(x + e) - f(x - e)) / (2.0 * steps[i])
    return grad


_INFEASIBLE = 1e20


def _minimise(objective: Callable[[np.ndarray], float], starts: list[np.ndarray], bounds) -> Any:
    """Best Nelder-Mead optimum over several starts, or ``None`` if none is feasible."""
    best = None
    options = {"xatol": 1e-9, "fatol": 1e-10, "maxiter": 5000, "maxfev": 10000}
    for x0 in starts:
        if objective(x0) >= _INFEASIBLE:
            continue
        result = minimize(objective, x0, method="Nelder-Mead", bounds=bounds, options=options)
        # A restart from the first optimum escapes Nelder-Mead's occasional early stall.
        result = minimize(objective, result.x, method="Nelder-Mead", bounds=bounds, options=options)
        if best is None or result.fun < best.fun:
            best = result
    if best is None or best.fun >= _INFEASIBLE:
        return None
    return best


def _penalised(nll: Callable[[np.ndarray], float]) -> Callable[[np.ndarray], float]:
    """Map infeasible parameters (outside the distribution's support) to a large constant."""
    def wrapped(v: np.ndarray) -> float:
        value = nll(v)
        return value if math.isfinite(value) else _INFEASIBLE
    return wrapped


# ---------------------------------------------------------------------------
# GEV
# ---------------------------------------------------------------------------
def fit_gev(x: np.ndarray) -> Fit:
    x = np.asarray(x, dtype="float64")
    x = x[np.isfinite(x)]
    if x.size < 3 or np.ptp(x) == 0:
        raise ValueError("not enough distinct values to fit a GEV distribution")
    sigma0 = math.sqrt(6.0) * float(x.std(ddof=1)) / math.pi
    mu0 = float(x.mean()) - _EULER_GAMMA * sigma0

    objective = _penalised(lambda v: gev_nll((v[0], math.exp(v[1]), v[2]), x))
    starts = [np.array([mu0, math.log(sigma0), xi0]) for xi0 in (-0.1, 0.0, 0.1)]
    best = _minimise(objective, starts, [(None, None), (None, None), XI_BOUNDS])
    if best is None:
        raise ValueError("GEV fit failed to find a feasible starting point")

    mu, sigma, xi = float(best.x[0]), math.exp(best.x[1]), float(best.x[2])
    theta = np.array([mu, sigma, xi])
    steps = np.array([1e-3 * sigma, 1e-3 * sigma, 1e-3])
    cov = _covariance(lambda p: gev_nll(p, x), theta, steps)
    return Fit(
        names=("location", "scale", "shape"),
        values=theta,
        cov=cov,
        nll=float(best.fun),
        n=int(x.size),
        converged=bool(best.success),
        shape_at_bound=xi <= XI_BOUNDS[0] + 1e-3 or xi >= XI_BOUNDS[1] - 1e-3,
    )


def gev_return_level(mu: float, sigma: float, xi: float, period: np.ndarray | float) -> np.ndarray:
    """Level exceeded on average once every ``period`` blocks (years)."""
    period = np.asarray(period, dtype="float64")
    y = -np.log1p(-1.0 / period)  # -log(1 - 1/T)
    if abs(xi) < _XI_ZERO:
        return mu - sigma * np.log(y)
    return mu - sigma / xi * (1.0 - y ** (-xi))


def _gev_levels(fit: Fit, periods: np.ndarray) -> tuple[np.ndarray, np.ndarray | None]:
    mu, sigma, xi = fit.values
    levels = gev_return_level(mu, sigma, xi, periods)
    if fit.cov is None:
        return levels, None
    steps = np.array([1e-3 * sigma, 1e-3 * sigma, 1e-3])
    se = np.empty(periods.size)
    for i, period in enumerate(periods):
        g = _gradient(lambda p, T=period: float(gev_return_level(p[0], p[1], p[2], T)), fit.values, steps)
        se[i] = math.sqrt(max(float(g @ fit.cov @ g), 0.0))
    return levels, se


# ---------------------------------------------------------------------------
# GPD / peaks over threshold
# ---------------------------------------------------------------------------
def decluster_runs(
    times: np.ndarray, values: np.ndarray, threshold: float, min_gap_hours: float
) -> tuple[np.ndarray, np.ndarray]:
    """Runs declustering: exceedances separated by more than ``min_gap_hours``
    start a new cluster; each cluster is represented by its maximum."""
    above = values > threshold
    if not np.any(above):
        return np.array([], dtype="datetime64[ms]"), np.array([], dtype="float64")
    t = times[above]
    v = values[above]
    gaps_hours = np.diff(t).astype("timedelta64[s]").astype(np.int64) / 3600.0
    new_cluster = np.concatenate([[True], gaps_hours > min_gap_hours])
    cluster_id = np.cumsum(new_cluster) - 1
    peak_positions = pd.Series(v).groupby(cluster_id).idxmax().to_numpy()
    return t[peak_positions], v[peak_positions]


def fit_gpd(excesses: np.ndarray) -> Fit:
    y = np.asarray(excesses, dtype="float64")
    y = y[np.isfinite(y)]
    if y.size < 3 or np.ptp(y) == 0:
        raise ValueError("not enough distinct excesses to fit a GPD")
    sigma0 = float(y.mean())

    objective = _penalised(lambda v: gpd_nll((math.exp(v[0]), v[1]), y))
    starts = [np.array([math.log(sigma0), xi0]) for xi0 in (-0.1, 0.0, 0.1)]
    best = _minimise(objective, starts, [(None, None), XI_BOUNDS])
    if best is None:
        raise ValueError("GPD fit failed to find a feasible starting point")

    sigma, xi = math.exp(best.x[0]), float(best.x[1])
    theta = np.array([sigma, xi])
    cov = _covariance(lambda p: gpd_nll(p, y), theta, np.array([1e-3 * sigma, 1e-3]))
    return Fit(
        names=("scale", "shape"),
        values=theta,
        cov=cov,
        nll=float(best.fun),
        n=int(y.size),
        converged=bool(best.success),
        shape_at_bound=xi <= XI_BOUNDS[0] + 1e-3 or xi >= XI_BOUNDS[1] - 1e-3,
    )


def gpd_return_level(
    threshold: float, sigma: float, xi: float, rate: float, period: np.ndarray | float
) -> np.ndarray:
    """Level exceeded on average once every ``period`` years, given ``rate``
    independent exceedances of ``threshold`` per year. Undefined (NaN) when
    ``rate * period <= 1``, i.e. below the threshold itself."""
    m = rate * np.asarray(period, dtype="float64")
    with np.errstate(invalid="ignore", divide="ignore"):
        if abs(xi) < _XI_ZERO:
            level = threshold + sigma * np.log(m)
        else:
            level = threshold + sigma / xi * (m**xi - 1.0)
    return np.where(m > 1.0, level, np.nan)


def _gpd_levels(
    fit: Fit, threshold: float, rate: float, rate_var: float, periods: np.ndarray
) -> tuple[np.ndarray, np.ndarray | None]:
    sigma, xi = fit.values
    levels = gpd_return_level(threshold, sigma, xi, rate, periods)
    if fit.cov is None:
        return levels, None
    cov = np.zeros((3, 3))  # parameter order: rate, scale, shape
    cov[0, 0] = rate_var
    cov[1:, 1:] = fit.cov
    theta = np.array([rate, sigma, xi])
    steps = np.array([1e-4 * rate, 1e-3 * sigma, 1e-3])
    se = np.full(periods.size, np.nan)
    for i, period in enumerate(periods):
        if not np.isfinite(levels[i]) or rate * period <= 1.0 + 1e-6:
            continue
        g = _gradient(
            lambda p, T=period: float(gpd_return_level(threshold, p[1], p[2], p[0], T)), theta, steps
        )
        se[i] = math.sqrt(max(float(g @ cov @ g), 0.0))
    return levels, se


# ---------------------------------------------------------------------------
# Result assembly
# ---------------------------------------------------------------------------
def _curve_periods(extra: Sequence[float]) -> np.ndarray:
    grid = np.geomspace(1.05, CURVE_MAX_PERIOD, CURVE_POINTS)
    return np.unique(np.concatenate([grid, np.asarray(extra, dtype="float64")]))


def _level_rows(periods, levels, se, data_years: float) -> list[dict[str, Any]]:
    rows = []
    for i, period in enumerate(periods):
        level = float(levels[i]) if np.isfinite(levels[i]) else None
        s = float(se[i]) if se is not None and np.isfinite(se[i]) else None
        rows.append({
            "period": float(period),
            "level": level,
            "se": s,
            "lower": level - _Z95 * s if level is not None and s is not None else None,
            "upper": level + _Z95 * s if level is not None and s is not None else None,
            "extrapolated": bool(period > EXTRAPOLATION_FACTOR * data_years),
        })
    return rows


def _curve(periods, levels, se) -> dict[str, list]:
    keep = np.isfinite(levels)
    lower = levels - _Z95 * se if se is not None else np.full(levels.shape, np.nan)
    upper = levels + _Z95 * se if se is not None else np.full(levels.shape, np.nan)
    return {
        "period": periods[keep].tolist(),
        "level": levels[keep].tolist(),
        "lower": lower[keep].tolist(),
        "upper": upper[keep].tolist(),
    }


def _failure(method: str, reason: str, **extra: Any) -> dict[str, Any]:
    return {"ok": False, "method": method, "reason": reason, **extra}


def block_maxima_gev(
    maxima: np.ndarray, years: np.ndarray, max_times: Sequence[Any], periods: Sequence[float]
) -> dict[str, Any]:
    """Fit a GEV to annual maxima and compute return levels."""
    method = "GEV fitted to annual maxima (block maxima)"
    maxima = np.asarray(maxima, dtype="float64")
    n = int(np.isfinite(maxima).sum())
    if n < MIN_BLOCKS:
        return _failure(method, f"needs at least {MIN_BLOCKS} complete years; {n} available", n=n)
    try:
        fit = fit_gev(maxima)
    except ValueError as exc:
        return _failure(method, str(exc), n=n)

    periods_arr = np.asarray(periods, dtype="float64")
    levels, se = _gev_levels(fit, periods_arr)
    curve_periods = _curve_periods(periods)
    curve_levels, curve_se = _gev_levels(fit, curve_periods)

    order = np.argsort(maxima)
    ranks = np.arange(1, n + 1)
    plotting = (ranks - 0.44) / (n + 0.12)  # Gringorten plotting positions
    return {
        "ok": True,
        "method": method,
        "n": n,
        "parameters": fit.describe(),
        "log_likelihood": -fit.nll,
        "aic": 2 * len(fit.names) + 2 * fit.nll,
        "converged": fit.converged,
        "shape_at_bound": fit.shape_at_bound,
        "covariance_available": fit.cov is not None,
        "return_levels": _level_rows(periods_arr, levels, se, n),
        "curve": _curve(curve_periods, curve_levels, curve_se),
        "empirical": {
            "period": (1.0 / (1.0 - plotting)).tolist(),
            "value": maxima[order].tolist(),
            "year": [int(y) for y in np.asarray(years)[order]],
            "time": [pd.Timestamp(max_times[i]).isoformat() for i in order],
        },
    }


def peaks_over_threshold_gpd(
    times: np.ndarray,
    values: np.ndarray,
    effective_years: float,
    percentile: float,
    decluster_hours: float,
    periods: Sequence[float],
) -> dict[str, Any]:
    """Threshold at a percentile, runs declustering, GPD fit and return levels."""
    method = "GPD fitted to declustered peaks over threshold"
    values = np.asarray(values, dtype="float64")
    finite = np.isfinite(values)
    times, values = times[finite], values[finite]
    if values.size == 0 or effective_years <= 0:
        return _failure(method, "no data in complete years of the analysis period")

    threshold = float(np.percentile(values, percentile))
    peak_times, peaks = decluster_runs(times, values, threshold, decluster_hours)
    n_exceedances = int((values > threshold).sum())
    base = {
        "threshold": threshold,
        "percentile": percentile,
        "decluster_hours": decluster_hours,
        "n_exceedances": n_exceedances,
        "n_peaks": int(peaks.size),
        "effective_years": effective_years,
    }
    if peaks.size < MIN_PEAKS:
        return _failure(
            method,
            f"needs at least {MIN_PEAKS} independent peaks; {peaks.size} found "
            "(try a lower threshold percentile or a longer period)",
            **base,
        )
    try:
        fit = fit_gpd(peaks - threshold)
    except ValueError as exc:
        return _failure(method, str(exc), **base)

    rate = peaks.size / effective_years
    rate_var = rate / effective_years  # Poisson count over the effective record
    periods_arr = np.asarray(periods, dtype="float64")
    levels, se = _gpd_levels(fit, threshold, rate, rate_var, periods_arr)
    curve_periods = _curve_periods(periods)
    curve_levels, curve_se = _gpd_levels(fit, threshold, rate, rate_var, curve_periods)

    order = np.argsort(-peaks)
    ranks = np.arange(1, peaks.size + 1)
    empirical_periods = (peaks.size + 0.12) / ((ranks - 0.44) * rate)
    return {
        "ok": True,
        "method": method,
        **base,
        "rate_per_year": rate,
        "parameters": fit.describe(),
        "log_likelihood": -fit.nll,
        "aic": 2 * len(fit.names) + 2 * fit.nll,
        "converged": fit.converged,
        "shape_at_bound": fit.shape_at_bound,
        "covariance_available": fit.cov is not None,
        "return_levels": _level_rows(periods_arr, levels, se, effective_years),
        "curve": _curve(curve_periods, curve_levels, curve_se),
        "empirical": {
            "period": empirical_periods.tolist(),
            "value": peaks[order].tolist(),
            "time": [pd.Timestamp(t).isoformat() for t in peak_times[order]],
        },
    }
