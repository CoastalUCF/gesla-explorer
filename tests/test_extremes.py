"""Checks the extreme-value code against SciPy's reference distributions."""
import numpy as np
import pandas as pd
import pytest
from scipy import stats

from gesla_explorer.analysis.extremes import (
    block_maxima_gev, decluster_runs, fit_gev, fit_gpd, gev_return_level, gpd_return_level,
    peaks_over_threshold_gpd,
)


def test_gev_return_level_matches_scipy():
    mu, sigma, xi = 2.0, 0.2, -0.15
    periods = np.array([2.0, 10.0, 100.0, 1000.0])
    expected = stats.genextreme.ppf(1 - 1 / periods, c=-xi, loc=mu, scale=sigma)
    assert np.allclose(gev_return_level(mu, sigma, xi, periods), expected, rtol=1e-10)


def test_gev_gumbel_limit_is_continuous():
    near_zero = gev_return_level(1.0, 0.3, 1e-6, 100.0)
    gumbel = gev_return_level(1.0, 0.3, 0.0, 100.0)
    assert abs(near_zero - gumbel) < 1e-4


@pytest.mark.parametrize("xi", [-0.2, 0.0, 0.15])
def test_gev_fit_recovers_parameters(xi):
    sample = stats.genextreme.rvs(c=-xi, loc=2.0, scale=0.2, size=4000, random_state=7)
    fit = fit_gev(sample)
    assert fit.param("location") == pytest.approx(2.0, abs=0.02)
    assert fit.param("scale") == pytest.approx(0.2, abs=0.015)
    assert fit.param("shape") == pytest.approx(xi, abs=0.05)
    assert fit.cov is not None and fit.se("shape") < 0.05


@pytest.mark.parametrize("xi", [-0.15, 0.0, 0.1])
def test_gpd_fit_recovers_parameters(xi):
    excess = stats.genpareto.rvs(c=xi, scale=0.15, size=4000, random_state=11)
    fit = fit_gpd(excess)
    assert fit.param("scale") == pytest.approx(0.15, abs=0.015)
    assert fit.param("shape") == pytest.approx(xi, abs=0.05)


def test_gpd_return_level_formula_and_domain():
    level = gpd_return_level(1.0, 0.2, -0.1, rate=5.0, period=np.array([0.1, 10.0]))
    assert np.isnan(level[0])  # rate * period <= 1 lies below the threshold
    expected = 1.0 + 0.2 / -0.1 * ((5.0 * 10.0) ** -0.1 - 1.0)
    assert level[1] == pytest.approx(expected)


def test_declustering_merges_nearby_exceedances():
    times = pd.date_range("2000-01-01", periods=24 * 40, freq="h").to_numpy()
    values = np.zeros(times.size)
    for start, peak in ((24, 3.0), (60, 4.0), (24 * 20, 2.5)):  # two events 36 h apart, one later
        values[start:start + 6] = np.linspace(1.5, peak, 6)
    peak_times, peaks = decluster_runs(times, values, threshold=1.0, min_gap_hours=72)
    assert list(peaks) == [4.0, 2.5]
    peak_times, peaks = decluster_runs(times, values, threshold=1.0, min_gap_hours=12)
    assert list(peaks) == [3.0, 4.0, 2.5]
    assert peak_times[0] == times[29]


def test_block_maxima_result_structure():
    maxima = stats.genextreme.rvs(c=0.1, loc=3.0, scale=0.25, size=60, random_state=3)
    years = np.arange(1950, 2010)
    times = pd.to_datetime([f"{y}-01-15" for y in years])
    result = block_maxima_gev(maxima, years, list(times), [5, 10, 50, 100, 1000])
    assert result["ok"]
    levels = [row["level"] for row in result["return_levels"]]
    assert levels == sorted(levels)
    for row in result["return_levels"]:
        assert row["lower"] < row["level"] < row["upper"]
    assert result["return_levels"][-1]["extrapolated"]       # 1000 yr > 4 x 60 yr
    assert not result["return_levels"][0]["extrapolated"]
    assert len(result["empirical"]["value"]) == 60


def test_block_maxima_needs_enough_years():
    result = block_maxima_gev(np.array([1.0, 2.0, 3.0]), np.array([1, 2, 3]),
                              list(pd.to_datetime(["2000", "2001", "2002"])), [10])
    assert not result["ok"] and "at least" in result["reason"]


def test_peaks_over_threshold_end_to_end():
    rng = np.random.default_rng(5)
    times = pd.date_range("1990-01-01", "2010-01-01", freq="h", inclusive="left")
    hours = np.arange(times.size)
    values = np.sin(2 * np.pi * hours / 12.42) + rng.normal(0, 0.05, times.size)
    for centre in rng.uniform(0, times.size, 120).astype(int):
        lo, hi = max(0, centre - 30), min(times.size, centre + 30)
        values[lo:hi] += rng.gumbel(0.4, 0.15) * np.exp(-0.5 * ((hours[lo:hi] - centre) / 8.0) ** 2)
    result = peaks_over_threshold_gpd(times.to_numpy(), values, 20.0, 99.5, 72.0, [5, 10, 50, 100, 1000])
    assert result["ok"], result.get("reason")
    assert result["n_peaks"] >= 20
    assert result["rate_per_year"] == pytest.approx(result["n_peaks"] / 20.0)
    levels = [row["level"] for row in result["return_levels"]]
    assert levels == sorted(levels)
    assert all(level > result["threshold"] for level in levels)


def test_peaks_over_threshold_too_few_peaks():
    times = pd.date_range("2000-01-01", periods=200, freq="h").to_numpy()
    values = np.linspace(0, 1, 200)
    result = peaks_over_threshold_gpd(times, values, 0.02, 99.0, 72.0, [10])
    assert not result["ok"] and "independent peaks" in result["reason"]
