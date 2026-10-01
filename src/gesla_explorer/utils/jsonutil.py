"""JSON-safety helpers.

numpy scalars are not serialisable by the standard ``json`` module, and
``float('nan')`` / ``float('inf')`` serialise to the bare tokens ``NaN`` and
``Infinity``, which are invalid JSON and make a browser's ``JSON.parse``
throw. Every API payload built from numpy/pandas values goes through
:func:`to_jsonable` first.
"""
from __future__ import annotations

import datetime as _dt
import math
from typing import Any

import numpy as np
import pandas as pd


def to_jsonable(obj: Any) -> Any:
    """Recursively convert ``obj`` into plain JSON-compatible Python values."""
    if isinstance(obj, dict):
        return {str(k): to_jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [to_jsonable(v) for v in obj]
    if isinstance(obj, np.ndarray):
        return [to_jsonable(v) for v in obj.tolist()]
    if isinstance(obj, (bool, np.bool_)):
        return bool(obj)
    if isinstance(obj, np.integer):
        return int(obj)
    if isinstance(obj, (float, np.floating)):
        value = float(obj)
        return None if math.isnan(value) or math.isinf(value) else value
    if obj is pd.NaT:
        return None
    if isinstance(obj, (pd.Timestamp, _dt.datetime, _dt.date)):
        return obj.isoformat()
    return obj


def float_list(values: Any, digits: int = 4) -> list[float | None]:
    """Round an array-like of floats and return a JSON-safe list (NaN -> None).

    Much faster than :func:`to_jsonable` for long numeric series.
    """
    arr = np.round(np.asarray(values, dtype="float64"), digits)
    return [None if x != x or x in (math.inf, -math.inf) else x for x in arr.tolist()]
