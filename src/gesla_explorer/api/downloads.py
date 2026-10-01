"""Bulk downloads: streamed ZIP archives and plain URL lists.

The ZIP is generated on the fly and streamed to the client while it is
being written, so neither the server's memory nor its disk ever holds the
whole archive. Station files are plain text and deflate by roughly 5-8x,
which also cuts outbound transfer (the main per-download cost on AWS).
"""
from __future__ import annotations

import csv
import io
import zipfile
from collections.abc import Callable, Iterable, Iterator
from datetime import datetime, timezone
from typing import BinaryIO

COPY_CHUNK = 1024 * 1024

ZipSource = bytes | Callable[[], BinaryIO]


class _StreamSink(io.RawIOBase):
    """A write-only, non-seekable buffer that :class:`zipfile.ZipFile` writes
    into; the generator drains it after every chunk."""

    def __init__(self) -> None:
        self._chunks: list[bytes] = []
        self._written = 0

    def writable(self) -> bool:
        return True

    def write(self, data) -> int:  # type: ignore[override]
        chunk = bytes(data)
        self._chunks.append(chunk)
        self._written += len(chunk)
        return len(chunk)

    def tell(self) -> int:
        return self._written

    def drain(self) -> bytes:
        data = b"".join(self._chunks)
        self._chunks.clear()
        return data


def stream_zip(entries: Iterable[tuple[str, ZipSource]], compresslevel: int = 6) -> Iterator[bytes]:
    """Yield the bytes of a ZIP archive containing ``entries``.

    Each entry is ``(archive_name, source)`` where ``source`` is either the
    file's bytes or a callable returning a readable binary stream (opened
    lazily, one at a time, and always closed).
    """
    sink = _StreamSink()
    with zipfile.ZipFile(
        sink, mode="w", compression=zipfile.ZIP_DEFLATED, compresslevel=compresslevel, allowZip64=True
    ) as archive:
        for name, source in entries:
            with archive.open(name, mode="w", force_zip64=True) as target:
                if isinstance(source, (bytes, bytearray)):
                    target.write(source)
                else:
                    with source() as stream:
                        while True:
                            chunk = stream.read(COPY_CHUNK)
                            if not chunk:
                                break
                            target.write(chunk)
                            data = sink.drain()
                            if data:
                                yield data
            data = sink.drain()
            if data:
                yield data
    data = sink.drain()
    if data:
        yield data


def stations_csv(fields: Iterable[str], records: Iterable[dict]) -> bytes:
    """Station metadata as CSV (UTF-8 with BOM so spreadsheet software detects it)."""
    columns = list(fields)
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(columns)
    for record in records:
        writer.writerow(["" if record.get(c) is None else record.get(c) for c in columns])
    return ("﻿" + buffer.getvalue()).encode("utf-8")


def readme_text(
    *,
    title: str,
    layer_label: str,
    station_count: int,
    website: str | None,
    citation: str | None,
) -> bytes:
    generated = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = [
        f"{title} - data download",
        "=" * 60,
        f"Layer:     {layer_label}",
        f"Stations:  {station_count}",
        f"Generated: {generated}",
        "",
        "Contents",
        "--------",
        "stations.csv   metadata for every station in this archive",
        "<layer>/       one original station file per station",
        "",
        "File format",
        "-----------",
        "Each station file starts with '#'-prefixed metadata lines, followed by rows of:",
        "date (yyyy/mm/dd), time (hh:mm:ss), observed sea level (m), QC flag, use flag.",
        "Use a value only when the use flag is 1 and the QC flag is not 5 (missing).",
        "",
    ]
    if website or citation:
        lines += ["Citation", "--------"]
        if citation:
            lines.append(citation)
        if website:
            lines.append(f"More information: {website}")
        lines.append("")
    return "\n".join(lines).encode("utf-8")


def url_list_text(header_lines: list[str], urls: list[str]) -> bytes:
    body = [f"# {line}" for line in header_lines] + urls
    return ("\n".join(body) + "\n").encode("utf-8")
