import numpy as np
import pytest

from gesla_explorer.analysis.trends import linear_trend


def test_trend_recovers_slope_with_interval():
    rng = np.random.default_rng(0)
    years = np.arange(1960, 2020)
    values = 1.5 + 0.0032 * (years - 1960) + rng.normal(0, 0.01, years.size)
    trend = linear_trend(years, values)
    assert trend["slope_mm_per_year"] == pytest.approx(3.2, abs=0.3)
    assert trend["ci_low_mm_per_year"] < 3.2 < trend["ci_high_mm_per_year"]
    assert trend["theil_sen"]["slope_mm_per_year"] == pytest.approx(3.2, abs=0.4)
    assert trend["line"]["x"] == [1960.0, 2019.0]
    assert trend["p_value"] < 1e-6


def test_trend_requires_minimum_points_and_ignores_nan():
    assert linear_trend(np.array([2000, 2001, 2002]), np.array([1.0, 1.1, 1.2])) is None
    years = np.arange(2000, 2010).astype(float)
    values = years * 0.001
    values[3] = np.nan
    trend = linear_trend(years, values)
    assert trend["n_years"] == 9
