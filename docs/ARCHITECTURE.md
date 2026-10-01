# Architecture

GESLA Explorer is a single Python web application (Flask) that serves a
static single-page front end and a JSON API. All station data is read
through a storage abstraction, so the same code runs against a local folder
or an Amazon S3 bucket.

```text
 Browser (Leaflet map, Plotly charts)
        │  HTTPS
        ▼
 [optional CDN, e.g. CloudFront] ── caches static files and cacheable API responses
        │
        ▼
 gunicorn ─► Flask app (gesla_explorer)
                 │
                 ├── api/            HTTP endpoints, streamed ZIP downloads
                 ├── analysis/       aggregation, trends, GEV / GPD statistics
                 ├── data/           catalogs, layers, repository, derived data
                 └── storage/        LocalStorage | S3Storage
                                            │
             local disk cache  ◄────────────┤
             (derived Parquet)              ▼
                                  data folder or S3 prefix
                                  (station files, catalogs, prebuilt Parquet)
```

## Components

| Module | Responsibility |
| --- | --- |
| `config.py` | Reads settings from `GESLA_*` environment variables (and `.env`). |
| `storage/` | `Storage` interface with `LocalStorage` and `S3Storage`: stat, streamed reads, ranged reads, listing, presigned URLs. |
| `data/gesla_format.py` | Parses GESLA headers (with ranged reads) and defines the data columns. |
| `data/layers.py` | Loads and validates `catalog/layers.json` and layer manifests. |
| `data/catalog.py` | Builds catalogs offline (`build-catalog`) and loads them at start-up. |
| `data/derived.py` | Streams a raw station file into `hourly.parquet` and `native.parquet`. |
| `data/repository.py` | Resolves `(layer, station)` ids, finds or builds derived data, caches it. |
| `analysis/` | Pure computation: chart aggregation, preprocessing, trends, extremes, the report. |
| `api/` | Flask blueprint, consistent JSON errors, streamed downloads. |
| `web.py` | Gzip compression, CORS, security headers, reverse-proxy support. |
| `static/` | The front end: `index.html`, `css/app.css`, ES modules in `js/`. |

### Front-end modules

| File | Responsibility |
| --- | --- |
| `main.js` | Start-up: loads configuration and layers, wires modules together. |
| `state.js` | Shared state and a small event bus. |
| `api.js` | API client. |
| `map.js` | Leaflet map, canvas markers, basemaps, legend. |
| `draw.js` | Polygon and rectangle drawing. |
| `selection.js` | Selection set, selection card, downloads. |
| `filters.js` | Search and filters. |
| `panel.js` | Station drawer: header, tabs, time series, metadata, deep links. |
| `analysis.js` | Extremes & trends tab. |
| `charts.js` | Plotly chart builders. |
| `format.js`, `config.js` | Helpers and front-end settings. |

## Request flow

**Start-up.** The app loads `catalog/layers.json` and each
`catalog/<layer>.json` (a few MB in total). Nothing else is read, so start-up
takes well under a second, even against S3.

**Map.** The browser requests `/api/layers/<layer>/stations`: a pre-serialised
JSON document with an `ETag`, compressed with gzip (about 310 KB on the wire,
1.4 MB uncompressed, for ~6,700 stations) and cacheable by the browser and a
CDN.

**Opening a station.** The first request for a station asks the repository
for its derived data:

1. prebuilt files under `derived/<collection>/<station>/` in storage, if present;
2. otherwise the local disk cache, if it matches the raw file's size and version;
3. otherwise the raw file is streamed from storage and parsed once, in chunks,
   into the cache (1–7 s for the largest records).

The hourly table (at most ~900,000 rows for a century-long record) is then kept
in an in-memory LRU cache, and every chart and statistic is computed from it
in tens to hundreds of milliseconds.

**Analysis.** Results are deterministic for a station version and parameter
set, so they are cached in memory and marked cacheable (`Cache-Control` +
`ETag`) for a CDN. The analysis only runs when the user opens the *Extremes &
trends* tab.

**Downloads.** Single files: a link to the collection's public host when one
is configured (for GESLA-4.1, the CloudFront distribution), otherwise a
redirect to a presigned S3 URL (bytes go directly from S3 to the user) or,
for local storage, a streamed file. Bulk:
a ZIP archive written while it is being sent, one file at a time, so memory
use stays constant; plain-text station files compress about 5–8×, which also
reduces outbound transfer.

## Design choices for low running cost

- **No per-request scans**: catalogs are built offline.
- **Parse once**: raw text is converted to compact Parquet once, optionally
  ahead of time with `build-derived`.
- **Bounded memory**: chunked parsing, LRU caches with configurable sizes, a
  disk-cache budget with least-recently-used pruning.
- **Lazy work**: statistics are computed only when their tab is opened.
- **Cacheable responses**: `ETag`/`Cache-Control` on catalogs, series and
  analysis results; compressed JSON.
- **Direct downloads**: public CDN links (or presigned S3 links) for
  individual files and URL lists, so those bytes never pass through the app.
- **Request limits**: maximum points per chart and maximum size of a bulk
  download are configurable.

## Concurrency

gunicorn runs a few worker processes, each with several threads. Each process
has its own caches. Loading or building the same station twice at the same
time is prevented by per-key locks, so simultaneous requests for a new station
(the browser asks for several views at once) trigger one parse, not several.

## Extending

- **New statistics**: add a pure function under `analysis/`, include it in
  `analysis/report.py`, and render it in `static/js/analysis.js`.
- **Detiding**: see [METHODS.md](METHODS.md#planned-detiding).
- **Other datasets** (for example wave-buoy records): the storage, catalog,
  caching and download layers are format-agnostic; a new dataset needs its own
  file-format reader in place of `data/gesla_format.py` and `data/derived.py`.
