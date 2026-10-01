"""The GESLA station file format.

Each file is plain text: a block of ``#``-prefixed metadata lines followed by
whitespace-separated data rows::

    # SITE NAME Aberdeen
    # LATITUDE      57.14402800
    ...
    1930/01/01 00:00:00 -99.9999 5 0

Data columns are date, time, observed sea level (m), QC flag and a
use-in-analysis flag. Two rules from the format documentation are applied
throughout this package:

* The header ends at the first line that does not start with ``#``; the
  number of header lines is never assumed.
* Missing values are identified from the flags (``use_flag == 1`` and
  ``qc_flag != 5`` means usable), never by comparing the sea level with the
  file's NULL VALUE, which is not the same sentinel in every file.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from ..storage import Storage

# (key, label) where label is the literal text after "# " in the file.
_FIELD_LABELS: list[tuple[str, str]] = [
    ("format_version", "FORMAT VERSION"),
    ("site_name", "SITE NAME"),
    ("site_code", "SITE CODE"),
    ("country", "COUNTRY"),
    ("contributor_website", "CONTRIBUTOR WEBSITE"),
    ("contributor_contact", "CONTRIBUTOR CONTACT"),
    ("contributor", "CONTRIBUTOR"),
    ("originator_website", "ORIGINATOR WEBSITE"),
    ("originator_contact", "ORIGINATOR CONTACT"),
    ("originator", "ORGINATOR"),  # sic: the literal field name used in GESLA files
    ("originator", "ORIGINATOR"),
    ("latitude", "LATITUDE"),
    ("longitude", "LONGITUDE"),
    ("coordinate_system", "COORDINATE SYSTEM"),
    ("start_date", "START DATE/TIME"),
    ("end_date", "END DATE/TIME"),
    ("number_of_years", "NUMBER OF YEARS"),
    ("time_zone_hours", "TIME ZONE HOURS"),
    ("datum_information", "DATUM INFORMATION"),
    ("instrument", "INSTRUMENT"),
    ("precision", "PRECISION"),
    ("null_value", "NULL VALUE"),
    ("gauge_type", "GAUGE TYPE"),
    ("overall_record_quality", "OVERALL RECORD QUALITY"),
    ("creation_date_utc", "CREATION DATE UTC"),
    ("note", "NOTE"),
]
# Longest label first so "CONTRIBUTOR WEBSITE" wins over "CONTRIBUTOR".
_LABELS_SORTED = sorted(_FIELD_LABELS, key=lambda kv: -len(kv[1]))
_DATE_FORMAT = "%Y/%m/%d %H:%M:%S"

DATA_COLUMNS = ["date", "time", "sea_level", "qc_flag", "use_flag"]

_INITIAL_HEADER_BYTES = 16 * 1024
_MAX_HEADER_BYTES = 1024 * 1024


def _extract_field(line: str) -> tuple[str, str] | None:
    text = line[1:].strip() if line.startswith("#") else line.strip()
    for key, label in _LABELS_SORTED:
        if text.startswith(label):
            rest = text[len(label):]
            # Require a separator so e.g. "NOTE" never matches "NOTEWORTHY".
            if rest and not rest[0].isspace():
                continue
            return key, rest.strip()
    return None


def _to_float(value: str | None) -> float | None:
    try:
        return float(value) if value not in (None, "") else None
    except ValueError:
        return None


def _to_int(value: str | None) -> int | None:
    number = _to_float(value)
    return int(number) if number is not None else None


def _to_datetime(value: str | None) -> datetime | None:
    try:
        return datetime.strptime(value, _DATE_FORMAT) if value else None
    except ValueError:
        return None


def parse_header_lines(lines: list[str]) -> dict[str, Any]:
    """Parse ``#`` header lines into a typed dictionary.

    Unknown lines (column descriptions, QC flag legend) are ignored. Fields
    absent from a file are absent from the result.
    """
    fields: dict[str, str] = {}
    for line in lines:
        extracted = _extract_field(line)
        if extracted is not None:
            key, value = extracted
            fields.setdefault(key, value)

    header: dict[str, Any] = dict(fields)
    if "format_version" in header:
        # The first line also carries "Web: ... Email: ..." after the version number.
        parts = header["format_version"].split()
        header["format_version"] = parts[0] if parts else None
    for key in ("latitude", "longitude"):
        if key in header:
            header[key] = _to_float(header[key])
    for key in ("number_of_years", "time_zone_hours"):
        if key in header:
            header[key] = _to_int(header[key])
    for key in ("start_date", "end_date"):
        if key in header:
            header[key] = _to_datetime(header[key])
    # Blank optional fields ("# CONTRIBUTOR WEBSITE ") become None.
    return {k: (None if isinstance(v, str) and not v else v) for k, v in header.items()}


def split_header(text: str) -> tuple[list[str], bool]:
    """Return (header lines, header_complete) for the start of a file."""
    lines = text.splitlines()
    header: list[str] = []
    for line in lines:
        if not line.startswith("#"):
            return header, True
        header.append(line)
    return header, False


def read_header(storage: Storage, key: str) -> dict[str, Any]:
    """Read and parse a station file's header with ranged reads.

    Only the first few kilobytes are fetched, which matters on S3 where the
    file behind ``key`` can be hundreds of megabytes.
    """
    size = _INITIAL_HEADER_BYTES
    while True:
        chunk = storage.read_range(key, 0, size)
        text = chunk.decode("utf-8", errors="replace")
        lines, complete = split_header(text)
        if complete or len(chunk) < size or size >= _MAX_HEADER_BYTES:
            if not complete and len(chunk) >= size:
                # Header larger than the cap: drop the possibly truncated last line.
                lines = lines[:-1]
            return parse_header_lines(lines)
        size *= 4
