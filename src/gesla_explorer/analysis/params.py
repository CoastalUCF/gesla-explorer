"""User-adjustable analysis parameters and their validation."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass

DEMEAN_OPTIONS = ("none", "period", "annual")
RETURN_PERIODS: tuple[int, ...] = (5, 10, 50, 100, 1000)

DEFAULTS = {
    "demean": "none",
    "min_completeness": 75.0,
    "pot_percentile": 99.5,
    "decluster_hours": 72.0,
}

_YEAR_RANGE = (1700, 2200)


class ParameterError(ValueError):
    """Invalid analysis parameter (reported to the client as HTTP 400)."""

    def __init__(self, name: str, message: str) -> None:
        super().__init__(f"{name}: {message}")
        self.name = name


def _optional_year(args: Mapping[str, str], name: str) -> int | None:
    raw = (args.get(name) or "").strip()
    if not raw:
        return None
    try:
        year = int(raw)
    except ValueError as exc:
        raise ParameterError(name, "must be a whole year, e.g. 1990") from exc
    if not _YEAR_RANGE[0] <= year <= _YEAR_RANGE[1]:
        raise ParameterError(name, f"must be between {_YEAR_RANGE[0]} and {_YEAR_RANGE[1]}")
    return year


def _number(args: Mapping[str, str], name: str, low: float, high: float) -> float:
    raw = (args.get(name) or "").strip()
    if not raw:
        return float(DEFAULTS[name])
    try:
        value = float(raw)
    except ValueError as exc:
        raise ParameterError(name, "must be a number") from exc
    if not low <= value <= high:
        raise ParameterError(name, f"must be between {low:g} and {high:g}")
    return value


@dataclass(frozen=True)
class AnalysisParams:
    """Parameters for one analysis run.

    ``start_year``/``end_year`` select the analysis period (default: the
    whole record) and apply to trends and to both extreme-value methods.
    ``demean`` chooses the reference level:

    * ``none``   - values relative to the station datum, as recorded;
    * ``period`` - the mean over the analysis period is removed;
    * ``annual`` - each calendar year's mean is removed, which strips
      mean-sea-level variability and long-term trend from the extremes.
    """

    start_year: int | None = None
    end_year: int | None = None
    demean: str = DEFAULTS["demean"]
    min_completeness: float = DEFAULTS["min_completeness"]
    pot_percentile: float = DEFAULTS["pot_percentile"]
    decluster_hours: float = DEFAULTS["decluster_hours"]
    return_periods: tuple[int, ...] = RETURN_PERIODS

    @classmethod
    def from_query(cls, args: Mapping[str, str]) -> "AnalysisParams":
        start = _optional_year(args, "start_year")
        end = _optional_year(args, "end_year")
        if start is not None and end is not None and start > end:
            raise ParameterError("start_year", "must not be after end_year")
        demean = (args.get("demean") or DEFAULTS["demean"]).strip().lower()
        if demean not in DEMEAN_OPTIONS:
            raise ParameterError("demean", f"must be one of {', '.join(DEMEAN_OPTIONS)}")
        return cls(
            start_year=start,
            end_year=end,
            demean=demean,
            min_completeness=_number(args, "min_completeness", 0.0, 100.0),
            pot_percentile=_number(args, "pot_percentile", 90.0, 99.99),
            decluster_hours=_number(args, "decluster_hours", 1.0, 720.0),
        )

    def cache_key(self) -> tuple:
        return tuple(sorted(asdict(self).items()))

    def to_dict(self) -> dict:
        data = asdict(self)
        data["return_periods"] = list(self.return_periods)
        return data
