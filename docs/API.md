# HTTP API

All endpoints are under `/api/`, return JSON unless stated otherwise, and use
UTC times without a time-zone suffix (the GESLA convention). Responses are
gzip-compressed when the client sends `Accept-Encoding: gzip`.

## Errors

Every error has the same shape and an appropriate HTTP status:

```json
{"error": {"code": "unknown_station", "message": "Unknown station 'x' in layer 'gesla4'.", "details": {}}}
```

| Status | `code` values |
| --- | --- |
| 400 | `invalid_parameter`, `invalid_body`, `too_many_points`, `no_stations`, `too_many_stations`, `unknown_stations`, `selection_too_large`, `analysis_not_possible` |
| 404 | `unknown_layer`, `unknown_station`, `file_missing`, `not_found` |
| 500 | `internal_error` |

## Caching

Catalog, summary, time-series and analysis responses carry `ETag` and
`Cache-Control: public, max-age=3600`, and answer `If-None-Match` with
`304 Not Modified`. Their URLs are deterministic, so a CDN can cache them.

## General

### `GET /api/health`

```json
{"status": "ok", "version": "1.0.0", "layers": 2}
```

For load-balancer health checks.

### `GET /api/config`

Public settings used by the front end: request limits, analysis defaults,
dataset title, website and citation.

### `GET /api/layers`

```json
{
  "layers": [
    {"id": "gesla4", "label": "GESLA-4.1 · all records", "description": "...",
     "station_count": 6682, "total_bytes": 58973487378, "built_at": "2026-09-30T22:08:19Z"}
  ],
  "default": "gesla4",
  "title": "GESLA", "website": "https://gesla.org", "citation": "..."
}
```

`GET /api/config` also returns `public_urls`, a map from collection name to
its `public_url` (only collections that have one), so a front end can build
links itself.

## Stations

`{layer}` is a layer id and `{station}` a station id (the station file name).

### `GET /api/layers/{layer}/stations`

The layer catalog, column-oriented:

```json
{"layer": "gesla4", "station_count": 6682, "fields": ["id", "collection", "name", "..."], "rows": [["...", "..."]]}
```

Fields: `id`, `collection`, `name`, `code`, `country`, `contributor`, `lat`,
`lon`, `start`, `end` (ISO dates), `years`, `gauge_type`, `quality`, `bytes`
(raw file size), `badge`.

### `GET /api/layers/{layer}/stations/{station}`

`{"station": <catalog record>, "header": <every parsed header field>, "public_url": <link or null>}`.
`public_url` is the permanent public download link when the station's
collection has one (see [DATA.md](DATA.md#collections)).

### `GET /api/layers/{layer}/stations/{station}/summary`

Whole-record facts from the derived data: usable and total rows, QC flag
counts, native sampling interval, first/last usable time, and the default
time-series resolution. Builds the station's derived data on first use.

### `GET /api/layers/{layer}/stations/{station}/timeseries`

| Parameter | Values | Default |
| --- | --- | --- |
| `bucket` | `month`, `day`, `hour`, `raw` | `day` for records up to 3 years, else `month` |
| `start`, `end` | ISO date or date-time (inclusive) | whole record |

Aggregated buckets return `t`, `mean`, `min`, `max` arrays (sample-weighted
mean, extreme min/max within each interval); `raw` returns `t` and `v`. A
request that would exceed `GESLA_POINT_LIMIT` points is refused with
`too_many_points` (narrow the window or use a coarser bucket).

```json
{"station_id": "...", "layer": "gesla4", "bucket": "month", "n": 762,
 "t": ["1930-05", "..."], "mean": [2.3954, "..."], "min": [0.5239, "..."], "max": [4.1205, "..."]}
```

### `GET /api/layers/{layer}/stations/{station}/analysis`

Trends and extreme-value statistics (methods: [METHODS.md](METHODS.md)).

| Parameter | Range | Default | Meaning |
| --- | --- | --- | --- |
| `start_year`, `end_year` | 1700–2200 | full record | analysis period (trends and both extreme-value methods) |
| `demean` | `none`, `period`, `annual` | `none` | reference level |
| `min_completeness` | 0–100 | 75 | % of expected samples for a year to be used |
| `pot_percentile` | 90–99.99 | 99.5 | POT threshold percentile |
| `decluster_hours` | 1–720 | 72 | minimum gap between independent POT events |

Response (abridged; values from the Aberdeen record with default parameters):

```json
{
  "params": {"start_year": 1930, "end_year": 2026, "demean": "none", "return_periods": [5, 10, 50, 100, 1000], "...": "..."},
  "reference": {"demean": "none", "label": "Station datum", "offset_m": null},
  "record": {"usable_rows": 1154548, "interval_minutes": 15,
             "qc_flag_counts": {"1": 1153672, "2": 876, "3": 261873, "5": 167195}},
  "period": {"start_year": 1930, "end_year": 2026, "n_years": 78, "n_complete_years": 49, "effective_years": 45.505},
  "summary": {"mean_m": 2.540, "max_m": 5.31, "max_time": "2005-01-12T14:00:00", "mean_daily_range_m": 2.93},
  "annual": {"year": [], "max": [], "max_time": [], "mean_raw": [], "completeness": [], "complete": [], "in_period": []},
  "trends": {"msl": {"slope_mm_per_year": 1.375, "ci_low_mm_per_year": 0.954, "ci_high_mm_per_year": 1.797, "theil_sen": {}, "line": {}},
             "annual_max": {}, "caveat": "..."},
  "extremes": {
    "gev_bm": {"ok": true, "n": 49, "parameters": {"location": {"value": 4.889, "se": 0.022}, "scale": {}, "shape": {}},
               "return_levels": [{"period": 100, "level": 5.277, "lower": 5.182, "upper": 5.371, "se": 0.048, "extrapolated": false}],
               "curve": {"period": [], "level": [], "lower": [], "upper": []},
               "empirical": {"period": [], "value": [], "year": [], "time": []}},
    "gpd_pot": {"ok": true, "threshold": 4.558, "n_peaks": 389, "rate_per_year": 8.55, "...": "..."}
  },
  "return_levels": [{"period": 5, "gev": {}, "gpd": {}}],
  "warnings": ["29 of 78 years in the analysis period fall below ..."],
  "methods_note": "..."
}
```

When a method cannot be applied (too few complete years or peaks), its block
is `{"ok": false, "reason": "..."}` and the other method is still returned.

### `GET /api/layers/{layer}/stations/{station}/file`

The original station file. If the station's collection has a `public_url`,
this is a `302` redirect to that permanent link. Otherwise, with S3 storage it
is a `302` redirect to a time-limited presigned URL, and with local storage the
file is streamed.

## Bulk downloads

Both endpoints accept either JSON `{"station_ids": ["id1", "id2"]}` or a form
field `station_ids` (comma-separated), so they can be triggered by a plain
HTML form. All ids must belong to `{layer}`.

### `POST /api/layers/{layer}/downloads/zip`

Streams `application/zip` containing `README.txt` (layer, date, citation),
`stations.csv` (metadata, with a `download_url` column holding each station's
public link where one exists) and `{layer}/{station}` for each station. Limited to
`GESLA_MAX_BULK_STATIONS` stations and `GESLA_MAX_BULK_GB` of raw files.

### `POST /api/layers/{layer}/downloads/urls`

`text/plain`: one download URL per station, preceded by `#` comment lines.
Each URL is the station's public link if its collection has one, otherwise a
presigned S3 URL (S3 storage) or this API's `/file` URL (local storage).
Suitable for
`wget --content-disposition -i urls.txt`. Limited to
`GESLA_MAX_URL_LIST_STATIONS` stations.

## Cross-origin use

Set `GESLA_CORS_ORIGINS` to a comma-separated list of origins (or `*`) to let
pages on other sites call the API. Preflight (`OPTIONS`) requests are handled.
