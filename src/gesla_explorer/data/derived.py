"""Derived per-station data: compact Parquet files built from a raw station file.

Parsing a GESLA text file is by far the most expensive step in serving a
station (some files exceed 100 MB). It is therefore done once per file, and
the results are kept as two Parquet files:

``hourly.parquet``
    One row per clock hour that contains usable data: mean, min, max and
    number of samples. Every chart aggregation and all statistics are
    computed from this table, so they cost the same regardless of whether
    the station samples every minute or every hour. The file's schema
    metadata carries a JSON summary of the whole record (row counts, QC flag
    distribution, native sampling interval, source file identity).

``native.parquet``
    The usable observations at their native resolution (time, sea level, QC
    flag), stored in time-ordered row groups so a short window can be read
    without touching the rest of the file. Only the "Raw" chart view uses it.

The raw file is streamed in chunks, so memory stays bounded even for the
largest records. Both files are written to a temporary name and renamed
into place, so a crash never leaves a half-written file behind.
"""
from __future__ import annotations

import io
import json
import time
from collections import Counter
from pathlib import Path
from typing import Any, BinaryIO

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from ..storage import ObjectInfo
from .gesla_format import DATA_COLUMNS

DERIVED_SCHEMA_VERSION = 1
HOURLY_FILE = "hourly.parquet"
NATIVE_FILE = "native.parquet"
META_KEY = b"gesla_explorer"

CHUNK_ROWS = 1_000_000
NATIVE_ROW_GROUP = 250_000
_INTERVAL_SAMPLE_TARGET = 10_000

_NATIVE_SCHEMA = pa.schema(
    [("time", pa.timestamp("ms")), ("sea_level", pa.float32()), ("qc_flag", pa.int8())]
)


def _to_ms(times: pd.Series) -> np.ndarray:
    return times.to_numpy().astype("datetime64[ms]").astype(np.int64)


def _iso(value: Any) -> str | None:
    return None if value is None else pd.Timestamp(value).isoformat()


def build_derived(
    stream: BinaryIO, out_dir: Path, *, station_id: str, source: ObjectInfo
) -> dict[str, Any]:
    """Parse ``stream`` (a raw station file) and write both Parquet files.

    Returns the metadata dictionary stored in ``hourly.parquet``.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    hourly_tmp = out_dir / (HOURLY_FILE + ".tmp")
    native_tmp = out_dir / (NATIVE_FILE + ".tmp")

    total_rows = 0
    invalid_time_rows = 0
    usable_rows = 0
    qc_counts: Counter[int] = Counter()
    use_counts: Counter[int] = Counter()
    interval_counts: Counter[int] = Counter()
    first_usable = last_usable = None
    partials: list[pd.DataFrame] = []
    writer: pq.ParquetWriter | None = None

    text = io.TextIOWrapper(stream, encoding="utf-8", errors="replace", newline="")
    reader = pd.read_csv(
        text,
        sep=r"\s+",
        header=None,
        names=DATA_COLUMNS,
        comment="#",
        dtype={"date": str, "time": str},
        chunksize=CHUNK_ROWS,
        engine="c",
        on_bad_lines="skip",
    )
    try:
        writer = pq.ParquetWriter(native_tmp, _NATIVE_SCHEMA, compression="zstd")
        for chunk in reader:
            total_rows += len(chunk)
            times = pd.to_datetime(
                chunk["date"] + " " + chunk["time"], format="%Y/%m/%d %H:%M:%S", errors="coerce"
            )
            sea = pd.to_numeric(chunk["sea_level"], errors="coerce").to_numpy(dtype="float64")
            qc = pd.to_numeric(chunk["qc_flag"], errors="coerce").fillna(5).to_numpy().astype(np.int8)
            use = pd.to_numeric(chunk["use_flag"], errors="coerce").fillna(0).to_numpy().astype(np.int8)

            valid_time = times.notna().to_numpy()
            invalid_time_rows += int((~valid_time).sum())
            qc_counts.update(dict(zip(*np.unique(qc[valid_time], return_counts=True))))
            use_counts.update(dict(zip(*np.unique(use[valid_time], return_counts=True))))

            usable = valid_time & (use == 1) & (qc != 5) & np.isfinite(sea)
            n_usable = int(usable.sum())
            if n_usable == 0:
                continue
            usable_rows += n_usable
            t_usable = times[usable]
            v_usable = sea[usable]

            t_min, t_max = t_usable.min(), t_usable.max()
            first_usable = t_min if first_usable is None else min(first_usable, t_min)
            last_usable = t_max if last_usable is None else max(last_usable, t_max)

            t_ms = _to_ms(t_usable)
            if sum(interval_counts.values()) < _INTERVAL_SAMPLE_TARGET and t_ms.size > 1:
                steps = np.diff(t_ms) // 1000
                steps = steps[steps > 0]
                if steps.size:
                    interval_counts.update(dict(zip(*np.unique(steps, return_counts=True))))

            writer.write_table(
                pa.table(
                    {
                        "time": pa.array(t_ms, type=pa.timestamp("ms")),
                        "sea_level": pa.array(v_usable.astype(np.float32)),
                        "qc_flag": pa.array(qc[usable]),
                    },
                    schema=_NATIVE_SCHEMA,
                ),
                row_group_size=NATIVE_ROW_GROUP,
            )

            hours = t_usable.dt.floor("h")
            partial = (
                pd.DataFrame({"h": hours.to_numpy(), "v": v_usable})
                .groupby("h", sort=False)["v"]
                .agg(["sum", "count", "min", "max"])
            )
            partials.append(partial)
        writer.close()
        writer = None

        if partials:
            hourly = (
                pd.concat(partials)
                .groupby(level=0)
                .agg({"sum": "sum", "count": "sum", "min": "min", "max": "max"})
                .sort_index()
            )
        else:
            hourly = pd.DataFrame(
                {"sum": [], "count": [], "min": [], "max": []},
                index=pd.DatetimeIndex([], name="h"),
            )

        interval = int(max(interval_counts, key=interval_counts.get)) if interval_counts else None
        meta = {
            "schema_version": DERIVED_SCHEMA_VERSION,
            "station_id": station_id,
            "source_key": source.key,
            "source_size": source.size,
            "source_version": source.version,
            "total_rows": total_rows,
            "usable_rows": usable_rows,
            "invalid_time_rows": invalid_time_rows,
            "qc_flag_counts": {str(int(k)): int(v) for k, v in sorted(qc_counts.items())},
            "use_flag_counts": {str(int(k)): int(v) for k, v in sorted(use_counts.items())},
            "first_usable": _iso(first_usable),
            "last_usable": _iso(last_usable),
            "interval_seconds": interval,
            "hours_with_data": int(len(hourly)),
            "built_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }

        counts = hourly["count"].to_numpy(dtype="float64")
        with np.errstate(invalid="ignore", divide="ignore"):
            means = hourly["sum"].to_numpy(dtype="float64") / counts
        hourly_index = pd.DatetimeIndex(hourly.index)
        table = pa.table(
            {
                "time": pa.array(
                    hourly_index.to_numpy().astype("datetime64[ms]").astype(np.int64),
                    type=pa.timestamp("ms"),
                ),
                "mean": pa.array(means.astype(np.float32)),
                "min": pa.array(hourly["min"].to_numpy(dtype="float64").astype(np.float32)),
                "max": pa.array(hourly["max"].to_numpy(dtype="float64").astype(np.float32)),
                "n": pa.array(np.minimum(counts, 32767).astype(np.int16)),
            }
        )
        table = table.replace_schema_metadata({META_KEY: json.dumps(meta).encode("utf-8")})
        pq.write_table(table, hourly_tmp, compression="zstd")

        native_tmp.replace(out_dir / NATIVE_FILE)
        hourly_tmp.replace(out_dir / HOURLY_FILE)
        return meta
    except BaseException:
        if writer is not None:
            writer.close()
        hourly_tmp.unlink(missing_ok=True)
        native_tmp.unlink(missing_ok=True)
        raise


def read_meta(hourly_path: Path) -> dict[str, Any]:
    """The metadata block of an ``hourly.parquet`` file (reads the footer only)."""
    metadata = pq.read_schema(hourly_path).metadata or {}
    raw = metadata.get(META_KEY)
    return json.loads(raw) if raw else {}


def is_fresh(meta: dict[str, Any], source: ObjectInfo) -> bool:
    """Whether derived data was built from exactly this version of the source."""
    return (
        meta.get("schema_version") == DERIVED_SCHEMA_VERSION
        and meta.get("source_size") == source.size
        and meta.get("source_version") == source.version
    )


def load_hourly(hourly_path: Path) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Load the hourly table (DatetimeIndex; columns mean/min/max/n) and its metadata."""
    table = pq.read_table(hourly_path)
    raw = (table.schema.metadata or {}).get(META_KEY)
    meta = json.loads(raw) if raw else {}
    frame = table.to_pandas()
    index = pd.DatetimeIndex(frame.pop("time"), name="time")
    hourly = pd.DataFrame(
        {
            "mean": frame["mean"].to_numpy(dtype="float64"),
            "min": frame["min"].to_numpy(dtype="float64"),
            "max": frame["max"].to_numpy(dtype="float64"),
            "n": frame["n"].to_numpy(dtype="int32"),
        },
        index=index,
    )
    return hourly, meta


def read_native(
    native_path: Path, start: pd.Timestamp | None = None, end: pd.Timestamp | None = None
) -> pd.Series:
    """Native-resolution usable sea level between ``start`` and ``end`` (inclusive)."""
    expression = None
    if start is not None:
        expression = pc.field("time") >= pa.scalar(start.to_pydatetime(), pa.timestamp("ms"))
    if end is not None:
        upper = pc.field("time") <= pa.scalar(end.to_pydatetime(), pa.timestamp("ms"))
        expression = upper if expression is None else (expression & upper)
    table = pq.read_table(native_path, columns=["time", "sea_level"], filters=expression)
    frame = table.to_pandas()
    return pd.Series(
        frame["sea_level"].to_numpy(dtype="float64"),
        index=pd.DatetimeIndex(frame["time"], name="time"),
        name="sea_level",
    )
