# GESLA_stations — data folder

This folder holds the station data the application serves. **Its contents are
not part of the repository** (they are listed in `.gitignore`); the data
folder is shared separately. Drop a copy here, or point `GESLA_DATA_DIR` at a
folder anywhere else, and the application picks it up.

Expected layout:

```text
GESLA_stations/
├── catalog/
│   ├── layers.json           # collections and layers (required)
│   ├── gesla4.json           # station catalog per layer (built by: gesla-explorer build-catalog)
│   └── gesla4_dedup.json
├── manifests/
│   └── gesla4_dedup.csv      # station_id,collection rows for manifest-based layers
├── GESLA4.1/                 # original station files (one text file per station)
├── GESLA4.1_merged/          # merged records referenced by the deduplicated layer
└── derived/                  # optional prebuilt Parquet files (gesla-explorer build-derived)
```

The same layout is used under an S3 prefix when `GESLA_STORAGE=s3`.
See `docs/DATA.md` for the full description.
