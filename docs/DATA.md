# Data

## Layout

The application reads one data folder (`GESLA_DATA_DIR`, default
`GESLA_stations/` in the repository) or, with `GESLA_STORAGE=s3`, the same
layout under an S3 prefix:

```text
GESLA_stations/
├── catalog/
│   ├── layers.json            # required: collections and layers
│   ├── gesla4.json            # one catalog per layer (build-catalog)
│   └── gesla4_dedup.json
├── manifests/
│   └── gesla4_dedup.csv       # stations of a manifest-based layer
├── GESLA4.1/                  # a collection: one text file per station
├── GESLA4.1_merged/           # another collection
└── derived/                   # optional: prebuilt Parquet (build-derived)
    └── <collection>/<station_id>/{hourly,native}.parquet
```

Only `catalog/layers.json`, the catalogs, the manifests and the collections
are required. The data folder is not part of the repository; share it
separately and drop it into place.

## Station files

Plain-text GESLA files: `#`-prefixed metadata lines followed by rows of
`date time sea_level qc_flag use_flag`. The application:

- finds the end of the header by the first line without `#` (it never
  assumes a fixed header length);
- treats a value as usable only when `use_flag == 1` and `qc_flag != 5`
  (it never compares values with the file's `NULL VALUE`, which differs between
  files);
- uses the file name as the station id.

## `catalog/layers.json`

```json
{
  "schema_version": 1,
  "title": "GESLA",
  "website": "https://gesla.org",
  "citation": "Haigh et al. (2023) ... https://doi.org/10.1002/gdj3.174",
  "collections": {
    "gesla4": {
      "path": "GESLA4.1",
      "label": "GESLA-4.1 station files",
      "public_url": "https://d2lyy96te42c83.cloudfront.net/v4-1/"
    },
    "gesla4_merged": {
      "path": "GESLA4.1_merged",
      "label": "Merged duplicate records",
      "badge": "Merged record",
      "strip_name_suffix": "_AUTO",
      "contributor_regex": "primary/anchor source: (.+) \\([^()]*\\)$"
    }
  },
  "layers": [
    {
      "id": "gesla4",
      "label": "GESLA-4.1 · all records",
      "description": "Every station file in the GESLA-4.1 release.",
      "collection": "gesla4",
      "default": true
    },
    {
      "id": "gesla4_dedup",
      "label": "GESLA-4.1 · deduplicated",
      "description": "Co-located duplicate records combined into single series.",
      "manifest": "manifests/gesla4_dedup.csv"
    }
  ]
}
```

### Top level

| Key | Required | Meaning |
| --- | --- | --- |
| `schema_version` | no (1) | format version of this file |
| `title` | no | dataset name used in downloads |
| `website`, `citation` | no | shown in the app and written into every ZIP `README.txt` |
| `collections` | yes | name → collection (see below) |
| `layers` | yes | list of layers; order is the order in the layer menu |

### Collections

A collection is a folder (storage prefix) of station files. The value may be
just the path string, or an object:

| Key | Meaning |
| --- | --- |
| `path` | folder relative to the data root (or an absolute local path, for development only; S3 requires relative paths) |
| `label` | human-readable description |
| `badge` | short label shown next to every station from this collection (e.g. "Merged record") |
| `strip_name_suffix` | text removed from the end of site names for display |
| `contributor_regex` | regular expression whose first group is used as the contributor name |
| `public_url` | permanent public download link for the files, e.g. a CloudFront distribution in front of the data bucket. Either a base URL to which the station id is appended, or a template containing `{id}`. The id is percent-encoded (`@` becomes `%40`). |

**Public download links.** When a collection has `public_url`, single-file
downloads, URL lists, the metadata tables and the station panel all point at
that link, so the bytes are served by the public host instead of this
application. Collections without it, such as the merged records, are still
served by the application. ZIP archives are always assembled from the
application's own storage. For GESLA-4.1, the public copies are
`https://d2lyy96te42c83.cloudfront.net/v4-1/<station id>`; every one of the
6,682 links was checked against the release files.

### Layers

| Key | Meaning |
| --- | --- |
| `id` | letters, digits, `_`, `-`; used in URLs |
| `label`, `description` | shown in the layer menu |
| `collection` | the layer shows every file of this collection, **or** |
| `manifest` | the layer shows the stations listed in this CSV |
| `default` | `true` for the layer shown first |

### Manifests

A CSV with a header row and the columns `station_id` and `collection`:

```csv
station_id,collection
aberdeen-abe-gbr-bodc_AUTO,gesla4_merged
abashiri-347-jpn-uhslc_fd,gesla4
```

How a manifest is produced is outside the scope of this application.

## Catalogs

`gesla-explorer build-catalog` reads every station header (ranged reads, in
parallel) and writes `catalog/<layer_id>.json`. Each catalog is
column-oriented:

```json
{
  "schema_version": 1,
  "layer": "gesla4",
  "built_at": "2026-09-30T22:08:19Z",
  "station_count": 6682,
  "total_bytes": 58973487378,
  "fields": ["id", "collection", "name", "code", "country", "contributor",
             "lat", "lon", "start", "end", "years", "gauge_type", "quality",
             "bytes", "badge"],
  "rows": [["aberdeen-abe-gbr-bodc", "gesla4", "Aberdeen", "ABE", "GBR", "..."]],
  "skipped": []
}
```

Unreadable files are listed in `skipped` rather than failing the build.
Rebuild catalogs whenever station files are added, removed or replaced, then
restart the application.

## Derived data

For each station the application keeps two Parquet files (see
`data/derived.py`):

- `hourly.parquet` – per clock hour: mean, min, max and number of samples,
  plus a JSON metadata block (row counts, QC flag counts, sampling interval,
  identity of the source file);
- `native.parquet` – the usable observations at their native resolution.

They are built on first use into `GESLA_CACHE_DIR`, or ahead of time with:

```bash
gesla-explorer build-derived --workers 8                 # into <data dir>/derived
gesla-explorer build-derived --output D:/derived-build   # somewhere else
```

`build-derived` is incremental: stations whose files have not changed are
skipped. Prebuilt files found under `derived/` in storage are used as they are,
so rebuild them whenever the raw files change.

## Updating the data

1. Replace or add station files (and manifests) in the data folder or bucket.
2. `gesla-explorer build-catalog`
3. Optionally `gesla-explorer build-derived` (and upload `derived/` for S3).
4. Restart the application (or roll the deployment).

## Uploading to S3

The bucket holds exactly the folder layout above under a prefix, for example
`s3://your-bucket/gesla/`:

```bash
aws s3 sync GESLA_stations/ s3://your-bucket/gesla/ --exclude "*.tmp"
```

Collection paths in `layers.json` must be relative for S3.
