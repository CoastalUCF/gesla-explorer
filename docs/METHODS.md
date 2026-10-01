# Statistical methods

This page describes exactly what the *Extremes & trends* report computes.
The implementation is in `src/gesla_explorer/analysis/`; the extreme-value
code is tested against SciPy's reference distributions (`tests/test_extremes.py`).

All values are in metres. Only usable observations enter any statistic:
`use_flag == 1` and `qc_flag != 5`.

## 1. Hourly series

Each station is first reduced to one row per clock hour holding the mean,
minimum and maximum of the usable observations in that hour and their count.
All statistics below are computed from this hourly table, so the method is the
same for records sampled every minute, every 15 minutes or every hour.
Extremes use the **hourly maxima**; for hourly records this is simply the
observed value.

## 2. Year completeness

For every calendar year, completeness is the share of expected samples that
are present:

```text
completeness = hours with data / (hours in the year / max(1, sampling interval in hours))
```

The sampling interval is the most frequent time step of the record. Years
below the threshold (default **75 %**) are excluded from trends and from both
extreme-value methods; partial first and last years therefore usually count as
incomplete. The report states how many years were excluded.

## 3. Analysis period

`start_year`–`end_year` (default: the whole record) restricts trends and both
extreme-value fits to that period. The annual chart still shows every year,
with excluded years drawn hollow and the period shaded.

## 4. Reference level (demeaning)

| Option | Effect |
| --- | --- |
| Station datum | values as recorded, relative to the station's datum |
| Remove period mean | the mean of the analysis period is subtracted (levels relative to that period's mean sea level) |
| Remove annual means | each calendar year's mean is subtracted from that year's values |

Removing annual means strips inter-annual mean-sea-level variability and the
long-term sea-level trend from the extremes, leaving tide plus surge relative
to the year's mean sea level.

The **mean-sea-level trend is always computed on datum values**, since
demeaning would remove the very signal being measured.

## 5. Trends

Two annual series are fitted against the calendar year, using complete years
in the analysis period (at least 5):

- **Mean sea level**: annual mean of the hourly means (datum values).
- **Annual maxima**: annual maximum of the hourly maxima (with the chosen
  reference level).

For each, the report gives:

- the **ordinary least-squares** slope (mm/yr), its 95 % confidence interval
  from the t-distribution with *n − 2* degrees of freedom, the p-value and R²;
- the **Theil–Sen** slope (median of pairwise slopes) with its 95 % interval,
  as a robustness check.

Neither estimator accounts for serial correlation, vertical land motion, datum
shifts or instrument changes, so trends are indicative and not a substitute
for a dedicated sea-level trend study.

## 6. Block maxima: GEV

The annual maxima of complete years (at least **10**) are fitted with the
generalised extreme value distribution

```text
G(z) = exp{ −[1 + ξ (z − μ)/σ]^(−1/ξ) }
```

(Gumbel limit for ξ = 0) by **maximum likelihood**. The shape follows the usual
sea-level convention: ξ < 0 is a bounded tail, ξ > 0 a heavy tail. (SciPy's
`genextreme` uses the opposite sign.)

The **T-year return level** is the level exceeded on average once every T
years:

```text
z_T = μ − (σ/ξ) [1 − y_T^(−ξ)],   y_T = −log(1 − 1/T)
```

Empirical points use Gringorten plotting positions,
p_i = (i − 0.44)/(n + 0.12), plotted at T = 1/(1 − p_i).

## 7. Peaks over threshold: GPD

1. **Threshold** *u*: a percentile (default **99.5th**) of the hourly maxima in
   complete years of the period.
2. **Declustering** (runs method): exceedances separated by more than the
   declustering window (default **72 h**) belong to different events; each
   event is represented by its peak. This makes peaks approximately
   independent (storm surges typically last one to a few days).
3. At least **20** peaks are required. The excesses y = peak − u are fitted with
   the generalised Pareto distribution

   ```text
   H(y) = 1 − (1 + ξ y/σ)^(−1/ξ)
   ```

   by maximum likelihood.
4. The event rate λ is the number of peaks divided by the **effective record
   length** (hours of data in the complete years used, divided by 8,766 hours
   per year).
5. The T-year return level is

   ```text
   x_T = u + (σ/ξ) [(λT)^ξ − 1]     (u + σ log(λT) for ξ = 0)
   ```

   defined for λT > 1.

Empirical points: peaks ranked from largest (i = 1), plotted at
T_i = (n + 0.12) / ((i − 0.44) λ).

## 8. Fitting details and confidence intervals

- Maximum likelihood with Nelder–Mead from three starting values of ξ
  (−0.1, 0, 0.1), keeping the best optimum; the scale is optimised on a log
  scale to stay positive.
- ξ is bounded to **[−0.5, 0.5]**. Outside this range the maximum-likelihood
  estimator loses its usual properties (Coles, 2001, §3.3.2), and sea-level
  extremes practically never require it. A shape at the bound is reported as a
  warning.
- **Standard errors** come from the inverse of the observed information matrix
  (numerical Hessian of the negative log-likelihood).
- **95 % confidence intervals** of return levels use the delta method. For
  the GPD, the uncertainty of λ is included (Poisson variance λ / effective
  years).

Delta-method intervals are symmetric and become optimistic far beyond the
data. Return periods longer than **four times** the data length (complete years
for GEV, effective years for GPD) are marked † as strong extrapolations. The
1000-year level in particular should be read with this in mind: it is
provided because it is often requested, not because short records can
support it.

## 9. Other summary values

- **Highest level**: the largest hourly maximum in the analysis period (with
  the chosen reference level) and when it occurred.
- **Mean daily range** (a tidal-range proxy): the mean over days with at least
  half a day of data of (daily maximum − daily minimum).

## Planned: detiding

Removing the predicted astronomical tide (for example with a year-by-year
harmonic analysis) would give a non-tidal residual on which the same trend and
extreme-value code can run unchanged. Because harmonic analysis of long records
is comparatively expensive, it is designed to run once per station as a
background job and to store the residual as another derived Parquet file next
to `hourly.parquet`, rather than being computed on request. The insertion
point is documented in `analysis/preprocess.py`.

## References

- Coles, S. (2001). *An Introduction to Statistical Modeling of Extreme
  Values*. Springer, London.
- Gringorten, I.I. (1963). A plotting rule for extreme probability paper.
  *Journal of Geophysical Research*, 68(3), 813–814.
- Sen, P.K. (1968). Estimates of the regression coefficient based on Kendall's
  tau. *Journal of the American Statistical Association*, 63(324), 1379–1389.
