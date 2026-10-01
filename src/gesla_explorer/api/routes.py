"""API endpoints. See ``docs/API.md`` for request/response details."""
from __future__ import annotations

import hashlib
import io
import logging
import re
from datetime import datetime, timezone
from typing import Any

import pandas as pd
from flask import (
    Blueprint, Response, jsonify, redirect, request, send_file, stream_with_context, url_for,
)

from .. import __version__
from ..analysis.params import DEFAULTS, DEMEAN_OPTIONS, RETURN_PERIODS, AnalysisParams, ParameterError
from ..analysis.report import record_summary, run_analysis
from ..analysis.timeseries import BUCKETS, aggregate, default_bucket, estimate_points, raw_series
from ..data.catalog import FIELDS
from ..data.repository import StationData, StationFileMissing, StationRef, UnknownLayer, UnknownStation
from ..services import services
from ..utils.jsonutil import to_jsonable
from .downloads import readme_text, stations_csv, stream_zip, url_list_text
from .errors import APIError, bad_request, not_found

logger = logging.getLogger(__name__)

bp = Blueprint("api", __name__, url_prefix="/api")

CATALOG_MAX_AGE = 3600
DATA_MAX_AGE = 3600
CSV_FIELDS = tuple(f for f in FIELDS if f not in ("collection", "badge"))


# --------------------------------------------------------------------------- helpers
def _ref(layer_id: str, station_id: str) -> StationRef:
    try:
        return services().repo.resolve(layer_id, station_id)
    except UnknownLayer:
        raise not_found("unknown_layer", f"Unknown layer '{layer_id}'.",
                        available=sorted(services().catalogs)) from None
    except UnknownStation:
        raise not_found("unknown_station",
                        f"Unknown station '{station_id}' in layer '{layer_id}'.") from None


def _missing_file(ref: StationRef) -> APIError:
    return not_found("file_missing", f"The data file for '{ref.station_id}' is not available.")


def _station_data(ref: StationRef) -> StationData:
    try:
        return services().repo.station_data(ref)
    except StationFileMissing:
        raise _missing_file(ref) from None


def _time_arg(name: str) -> pd.Timestamp | None:
    raw = (request.args.get(name) or "").strip()
    if not raw:
        return None
    try:
        value = pd.Timestamp(raw)
    except (ValueError, TypeError):
        raise bad_request("invalid_parameter", f"{name}: not a valid date/time: {raw!r}") from None
    if value.tzinfo is not None:
        value = value.tz_convert("UTC").tz_localize(None)
    return value


def _etag(*parts: Any) -> str:
    return hashlib.sha1("|".join(map(str, parts)).encode("utf-8")).hexdigest()[:24]


def _cacheable(response: Response, etag: str, max_age: int) -> Response:
    response.set_etag(etag)
    response.cache_control.public = True
    response.cache_control.max_age = max_age
    return response.make_conditional(request)


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "stations"


def _requested_ids() -> list[str]:
    """Station ids from a JSON body ``{"station_ids": [...]}`` or a form field
    ``station_ids`` (comma-separated and/or repeated)."""
    if request.is_json:
        body = request.get_json(silent=True) or {}
        raw = body.get("station_ids")
        if not isinstance(raw, list) or not all(isinstance(x, str) for x in raw):
            raise bad_request("invalid_body", "'station_ids' must be a list of strings.")
        items = raw
    else:
        items = []
        for value in request.form.getlist("station_ids"):
            items.extend(value.split(","))
    seen: set[str] = set()
    ids: list[str] = []
    for item in items:
        sid = item.strip()
        if sid and sid not in seen:
            seen.add(sid)
            ids.append(sid)
    return ids


def _bulk_refs(layer_id: str, ids: list[str], max_count: int, max_bytes: int | None) -> list[StationRef]:
    svc = services()
    try:
        svc.repo.layer(layer_id)
    except UnknownLayer:
        raise not_found("unknown_layer", f"Unknown layer '{layer_id}'.") from None
    if not ids:
        raise bad_request("no_stations", "No stations were selected.")
    if len(ids) > max_count:
        raise bad_request(
            "too_many_stations",
            f"{len(ids):,} stations selected; at most {max_count:,} are allowed per request.",
            selected=len(ids), limit=max_count,
        )
    refs, unknown = [], []
    for sid in ids:
        try:
            refs.append(svc.repo.resolve(layer_id, sid))
        except UnknownStation:
            unknown.append(sid)
    if unknown:
        raise bad_request("unknown_stations", f"{len(unknown)} unknown station id(s).",
                          station_ids=unknown[:20])
    if max_bytes is not None:
        total = sum(int(r.record.get("bytes") or 0) for r in refs)
        if total > max_bytes:
            raise bad_request(
                "selection_too_large",
                f"The selection totals {total / 1024**3:.2f} GB; the limit for one archive is "
                f"{max_bytes / 1024**3:.2f} GB. Select fewer stations or download a URL list.",
                total_bytes=total, limit_bytes=max_bytes,
            )
    return refs


def _safe_opener(ref: StationRef):
    """Open a station file for the ZIP stream; a failure becomes a note inside
    the archive instead of corrupting the whole download."""
    def opener():
        try:
            return services().repo.open_raw(ref)
        except Exception:
            logger.exception("Could not open %s for a bulk download", ref.key)
            return io.BytesIO(f"ERROR: the file for {ref.station_id} could not be read.\n".encode())
    return opener


# --------------------------------------------------------------------------- general
@bp.get("/health")
def health():
    return jsonify({"status": "ok", "version": __version__, "layers": len(services().catalogs)})


@bp.get("/config")
def public_config():
    svc = services()
    s = svc.settings
    layers = svc.layers
    return jsonify({
        "version": __version__,
        "storage": s.storage,
        "title": layers.title if layers else None,
        "website": layers.website if layers else None,
        "citation": layers.citation if layers else None,
        "public_urls": {
            name: c.public_url for name, c in (layers.collections.items() if layers else []) if c.public_url
        },
        "limits": {
            "max_bulk_stations": s.max_bulk_stations,
            "max_bulk_bytes": s.max_bulk_bytes,
            "max_url_list_stations": s.max_url_list_stations,
            "point_limit": s.point_limit,
        },
        "analysis_defaults": {
            **DEFAULTS,
            "demean_options": list(DEMEAN_OPTIONS),
            "return_periods": list(RETURN_PERIODS),
        },
    })


@bp.get("/layers")
def list_layers():
    svc = services()
    if svc.layers is None:
        return jsonify({"layers": [], "default": None,
                        "message": "No catalog/layers.json found in the data folder."})
    layers = []
    for spec in svc.layers.layers:
        catalog = svc.catalogs.get(spec.id)
        if catalog is None:
            continue
        layers.append({
            "id": spec.id,
            "label": spec.label,
            "description": spec.description,
            "station_count": len(catalog),
            "total_bytes": catalog.total_bytes,
            "built_at": catalog.built_at,
        })
    ids = [layer["id"] for layer in layers]
    default = svc.layers.default_layer_id if svc.layers.default_layer_id in ids else (ids[0] if ids else None)
    return jsonify({
        "layers": layers,
        "default": default,
        "title": svc.layers.title,
        "website": svc.layers.website,
        "citation": svc.layers.citation,
    })


# --------------------------------------------------------------------------- stations
@bp.get("/layers/<layer_id>/stations")
def layer_stations(layer_id: str):
    try:
        catalog = services().repo.layer(layer_id)
    except UnknownLayer:
        raise not_found("unknown_layer", f"Unknown layer '{layer_id}'.") from None
    response = Response(catalog.payload, mimetype="application/json")
    return _cacheable(response, catalog.etag, CATALOG_MAX_AGE)


@bp.get("/layers/<layer_id>/stations/<station_id>")
def station_detail(layer_id: str, station_id: str):
    ref = _ref(layer_id, station_id)
    try:
        header = services().repo.header(ref)
    except Exception:
        logger.exception("Could not read header for %s", ref.key)
        raise _missing_file(ref) from None
    return jsonify(to_jsonable({
        "station": ref.record,
        "header": header,
        "public_url": services().repo.public_url(ref),
    }))


@bp.get("/layers/<layer_id>/stations/<station_id>/summary")
def station_summary(layer_id: str, station_id: str):
    ref = _ref(layer_id, station_id)
    data = _station_data(ref)
    payload = {
        "station_id": station_id,
        "layer": layer_id,
        "record": record_summary(data.meta),
        "first_time": data.first_time,
        "last_time": data.last_time,
        "hours_with_data": len(data.hourly),
        "default_bucket": default_bucket(data.hourly),
    }
    response = jsonify(to_jsonable(payload))
    return _cacheable(response, _etag("summary", data.version), DATA_MAX_AGE)


@bp.get("/layers/<layer_id>/stations/<station_id>/timeseries")
def station_timeseries(layer_id: str, station_id: str):
    svc = services()
    ref = _ref(layer_id, station_id)
    data = _station_data(ref)

    bucket = (request.args.get("bucket") or default_bucket(data.hourly)).lower()
    if bucket not in BUCKETS:
        raise bad_request("invalid_parameter", f"bucket: must be one of {', '.join(BUCKETS)}")
    start, end = _time_arg("start"), _time_arg("end")
    if start is not None and end is not None and start > end:
        raise bad_request("invalid_parameter", "start must not be after end")

    points = estimate_points(data.hourly, bucket, start, end)
    limit = svc.settings.point_limit
    if points > limit:
        raise bad_request(
            "too_many_points",
            f"This view would return {points:,} points (limit {limit:,}). "
            "Zoom into a shorter time window or choose a coarser resolution.",
            points=points, limit=limit,
        )

    if bucket == "raw":
        payload = raw_series(svc.repo.native_series(ref, start, end))
    else:
        payload = aggregate(data.hourly, bucket, start, end)
    payload.update({"station_id": station_id, "layer": layer_id, "bucket": bucket, "n": len(payload["t"])})
    response = jsonify(payload)
    return _cacheable(response, _etag("ts", data.version, bucket, start, end), DATA_MAX_AGE)


@bp.get("/layers/<layer_id>/stations/<station_id>/analysis")
def station_analysis(layer_id: str, station_id: str):
    svc = services()
    ref = _ref(layer_id, station_id)
    try:
        params = AnalysisParams.from_query(request.args)
    except ParameterError as exc:
        raise bad_request("invalid_parameter", str(exc), parameter=exc.name) from None
    data = _station_data(ref)

    def compute() -> dict[str, Any]:
        return to_jsonable(run_analysis(data.hourly, data.meta, params))

    try:
        result = svc.analysis_cache.get_or_create((ref.cache_key, data.version, params.cache_key()), compute)
    except ValueError as exc:
        raise bad_request("analysis_not_possible", str(exc)) from None
    response = jsonify({**result, "station_id": station_id, "layer": layer_id})
    return _cacheable(response, _etag("an", data.version, params.cache_key()), DATA_MAX_AGE)


@bp.get("/layers/<layer_id>/stations/<station_id>/file")
def station_file(layer_id: str, station_id: str):
    repo = services().repo
    ref = _ref(layer_id, station_id)
    public = repo.public_url(ref)
    if public:
        # Served by the public host (e.g. a CDN); this server holds no copy to check.
        return redirect(public, code=302)
    try:
        repo.raw_info(ref)
    except StationFileMissing:
        raise _missing_file(ref) from None

    url = repo.download_url(ref)
    if url:
        return redirect(url, code=302)
    path = repo.local_raw_path(ref)
    if path is not None:
        return send_file(path, mimetype="text/plain", as_attachment=True,
                         download_name=station_id, max_age=DATA_MAX_AGE, conditional=True)

    def chunks():
        with repo.open_raw(ref) as stream:
            while block := stream.read(1024 * 1024):
                yield block
    return Response(stream_with_context(chunks()), mimetype="text/plain", headers={
        "Content-Disposition": f'attachment; filename="{station_id}"',
    })


# --------------------------------------------------------------------------- downloads
@bp.post("/layers/<layer_id>/downloads/zip")
def download_zip(layer_id: str):
    svc = services()
    s = svc.settings
    refs = _bulk_refs(layer_id, _requested_ids(), s.max_bulk_stations, s.max_bulk_bytes)
    catalog = svc.repo.layer(layer_id)
    title = svc.layers.title if svc.layers else "Stations"

    entries: list[tuple[str, Any]] = [
        ("README.txt", readme_text(
            title=title, layer_label=catalog.spec.label, station_count=len(refs),
            website=svc.layers.website if svc.layers else None,
            citation=svc.layers.citation if svc.layers else None,
        )),
        ("stations.csv", stations_csv(
            CSV_FIELDS + ("download_url",),
            [{**r.record, "download_url": svc.repo.public_url(r)} for r in refs],
        )),
    ]
    entries += [(f"{layer_id}/{r.station_id}", _safe_opener(r)) for r in refs]

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d")
    filename = f"{_slug(title)}_{layer_id}_{len(refs)}-stations_{stamp}.zip"
    return Response(
        stream_with_context(stream_zip(entries, s.zip_compresslevel)),
        mimetype="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
            "X-Accel-Buffering": "no",
        },
    )


@bp.post("/layers/<layer_id>/downloads/urls")
def download_urls(layer_id: str):
    svc = services()
    refs = _bulk_refs(layer_id, _requested_ids(), svc.settings.max_url_list_stations, None)
    urls = []
    expiring = False
    for ref in refs:
        url = svc.repo.public_url(ref)
        if url is None:
            url = svc.repo.download_url(ref)
            expiring = expiring or (url is not None and svc.settings.storage == "s3")
        urls.append(url or url_for("api.station_file", layer_id=layer_id,
                                   station_id=ref.station_id, _external=True))
    title = svc.layers.title if svc.layers else "Stations"
    header = [
        f"{title} - {svc.repo.layer(layer_id).spec.label}",
        f"{len(urls)} station file URLs, generated "
        f"{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}",
    ]
    if expiring:
        header.append(f"Some links expire after {svc.settings.presign_expiry_s // 60} minutes.")
    header.append("Example: wget --content-disposition -i this_file.txt")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d")
    return Response(
        url_list_text(header, urls),
        mimetype="text/plain",
        headers={
            "Content-Disposition": f'attachment; filename="{_slug(title)}_{layer_id}_urls_{stamp}.txt"',
            "Cache-Control": "no-store",
        },
    )
