# GESLA Explorer

An interactive map, data-access service and statistics toolkit for the
[GESLA](https://gesla.org) (Global Extreme Sea Level Analysis) collection of
high-frequency tide-gauge records.

![GESLA Explorer: station map](docs/images/map.png)

## Features

- **Map of every station**, coloured by record length, with search and
  country / contributor / minimum-record-length filters. Records that share
  exact coordinates (the same gauge supplied by several providers) are grouped
  behind one marker.
- **Layers**: the full dataset and a deduplicated view in which co-located
  duplicate records are replaced by a single merged series.
- **Multi-station selection** by drawing a polygon or rectangle, with
  downloads as a streamed ZIP archive (original files + metadata CSV), a list
  of direct download links, or a metadata table.
- **Station panel** with metadata, a quality-control summary and a zoomable
  time series (monthly, daily, hourly and native resolution).
- **Extremes & trends report** per station:
  - linear trends of annual mean sea level and of annual maxima (least squares
    with 95 % confidence interval, plus a Theil–Sen cross-check), over the
    whole record by default or any period chosen by the user;
  - block maxima (annual maxima) with a **GEV** fit and peaks over threshold
    (declustered) with a **GPD** fit, giving return levels for **5, 10, 50,
    100 and 1000 years** with 95 % confidence intervals;
  - optional reference level: station datum, period mean removed, or annual
    means removed;
  - CSV/JSON export of every result, and PNG export of every chart.
- **Shareable links** to any station and tab.
- **Cost-aware design** for cloud hosting: prebuilt catalogs, compact derived
  Parquet data, in-memory and HTTP caching, compressed responses, and direct
  S3 download links (see [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)).

![Extremes and trends report](docs/images/analysis.png)

## Quick start

Requirements: Python 3.10 or newer.

### Start scripts

The start scripts look for a Python that already has the required packages
(an existing Anaconda installation works), then open the app in the browser:

- **Windows:** double-click `scripts\run_local.bat`, or run
  `.\scripts\run_local.ps1` in PowerShell. The `.bat` file also works where
  PowerShell's execution policy blocks scripts.
- **macOS / Linux:** `scripts/run_local.sh`

If no suitable Python is found, the script lists the interpreters it checked
and why each was rejected. Run it once with `-Setup` (Windows) or `--setup`
(macOS / Linux) to create `.venv` in the repository and install the
requirements; later runs use it automatically. To choose an interpreter
explicitly, pass `-Python C:\path\to\python.exe` (Windows) or set
`PYTHON=/path/to/python` (macOS / Linux). Other options: `-Port 5050` /
`5050` and `-NoBrowser` / `--no-browser`.

The station data folder and its catalogs must be in place first (steps 1 and 2
below).

> On Windows, `python` on the PATH is often only the Microsoft Store shortcut,
> which prints "Python was not found". The scripts detect this and skip it.

### Manual setup

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate      macOS/Linux: source .venv/bin/activate
pip install -e ".[dev]"
```

1. Put the station data folder at `GESLA_stations/` inside this repository
   (it is shared separately and never committed), or point `GESLA_DATA_DIR`
   at it. See [Data setup](#data-setup).
2. Build the station catalogs (once, and again whenever the data changes):

   ```bash
   gesla-explorer build-catalog
   ```

3. Check the setup and start the development server:

   ```bash
   gesla-explorer check
   gesla-explorer serve --open-browser
   ```

   The app runs at <http://127.0.0.1:5000/>.

## Data setup

The application reads everything from one data folder (or one S3 prefix with
the same layout):

```text
GESLA_stations/
├── catalog/
│   ├── layers.json          # which collections and layers exist (required)
│   └── <layer>.json         # station catalogs, written by build-catalog
├── manifests/
│   └── gesla4_dedup.csv     # station list of the deduplicated layer
├── GESLA4.1/                # original station files
├── GESLA4.1_merged/         # merged records used by the deduplicated layer
└── derived/                 # optional prebuilt Parquet data (build-derived)
```

`layers.json` declares *collections* (folders of station files) and *layers*
(what the map shows: a whole collection, or a manifest listing stations from
several collections). The full format is documented in
[docs/DATA.md](docs/DATA.md).

The first time a station is opened, its text file is parsed once into two
compact Parquet files (hourly statistics and native-resolution values), which
are cached. For a deployment, `gesla-explorer build-derived` precomputes them
for every station so no request ever parses a raw file.

## Configuration

All settings are environment variables; for local work they can live in a
`.env` file (copy [.env.example](.env.example)). The most important ones:

| Variable | Default | Purpose |
| --- | --- | --- |
| `GESLA_STORAGE` | `local` | `local` folder or `s3` bucket |
| `GESLA_DATA_DIR` | `GESLA_stations` | data folder (local storage) |
| `GESLA_S3_BUCKET`, `GESLA_S3_PREFIX` | – | data location (S3 storage) |
| `GESLA_CACHE_DIR` | per-user cache folder | derived-data cache |
| `GESLA_CACHE_MAX_GB` | `20` | disk budget for that cache |
| `GESLA_MAX_BULK_STATIONS` | `250` | stations per ZIP download |
| `GESLA_MAX_BULK_GB` | `5` | raw size per ZIP download |
| `GESLA_POINT_LIMIT` | `50000` | points per chart request |
| `GESLA_CORS_ORIGINS` | – | other sites allowed to call the API |
| `GESLA_PROXY_FIX` | `0` | set to `1` behind a load balancer / proxy |

The complete list, with comments, is in [.env.example](.env.example).

## Command-line tool

| Command | What it does |
| --- | --- |
| `gesla-explorer serve` | development web server (`--port`, `--open-browser`) |
| `gesla-explorer build-catalog` | read station headers, write `catalog/<layer>.json` |
| `gesla-explorer build-derived` | precompute Parquet data for all stations (`--workers`, `--output`) |
| `gesla-explorer check` | validate configuration and data, print a summary |

Without installing the package, use `python -m gesla_explorer <command>` with
`src` on `PYTHONPATH`.

## Project structure

```text
src/gesla_explorer/
├── app.py            Flask application factory
├── wsgi.py           production entry point (gunicorn)
├── cli.py            command-line tool
├── config.py         settings from environment variables
├── web.py            compression, CORS, security headers, proxy support
├── storage/          local-folder and S3 backends behind one interface
├── data/             GESLA file format, layers, catalogs, derived data, repository
├── analysis/         aggregation, preprocessing, trends, extreme-value statistics
├── api/              HTTP endpoints, error handling, streamed downloads
└── static/           single-page front end (HTML, CSS, JavaScript modules)
tests/                pytest suite with a synthetic data set
docs/                 architecture, data, API, methods and deployment guides
```

The front end is plain JavaScript modules with no build step; Leaflet and
Plotly are loaded from public CDNs.

## Development

```bash
pytest            # unit and API tests (synthetic data, no real files needed)
ruff check .      # lint
```

Tests build a small synthetic data folder on the fly, so they run anywhere.

## Deployment

The app is a standard WSGI application served by gunicorn and packaged with
the included [Dockerfile](Dockerfile). [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)
covers AWS hosting options, the S3 layout and IAM permissions, sizing and
cost considerations, and embedding the app in another website.

## Documentation

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) – components, request flow, caching
- [docs/DATA.md](docs/DATA.md) – data layout, `layers.json`, catalogs, derived data
- [docs/API.md](docs/API.md) – HTTP endpoints
- [docs/METHODS.md](docs/METHODS.md) – statistical methods and their caveats
- [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) – running in production on AWS

## Roadmap

- Detiding (harmonic analysis) as a background job, so trends and extremes
  can also be computed on the non-tidal residual. The hook is described in
  [docs/METHODS.md](docs/METHODS.md#planned-detiding).
- Integration into the joint GESLA / GLOBES website and final visual identity.
- Optionally serving the JavaScript libraries from this application instead
  of public CDNs (for a strict Content Security Policy).

## Data citation

When using GESLA data, please cite the dataset as described at
<https://gesla.org>, for example:

> Haigh, I.D., Marcos, M., Talke, S.A., Woodworth, P.L., Hunter, J.R.,
> Hague, B.S., Arns, A., Bradshaw, E. and Thompson, P. (2023). GESLA Version 3:
> A major update to the global higher-frequency sea-level dataset. *Geoscience
> Data Journal*, 10(3), 293–314. <https://doi.org/10.1002/gdj3.174>

The citation shown in the app and included in downloads is configured in
`catalog/layers.json`.

## License

To be decided before the repository is made public.
