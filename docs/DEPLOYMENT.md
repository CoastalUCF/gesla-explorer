# Deployment

GESLA Explorer is a WSGI application (Flask) served by gunicorn. The included
`Dockerfile` builds a production image; station data lives in S3.

## 1. Put the data in S3

Use a **private** bucket (Block Public Access on) and one prefix, for example
`s3://your-bucket/gesla/`, holding the layout from [DATA.md](DATA.md):

```bash
aws s3 sync GESLA_stations/ s3://your-bucket/gesla/ --exclude "*.tmp"
```

The data folder must be self-contained (relative collection paths in
`catalog/layers.json`). Catalogs can be built locally before the upload, or
directly against the bucket with write-capable credentials:

```bash
GESLA_STORAGE=s3 GESLA_S3_BUCKET=your-bucket GESLA_S3_PREFIX=gesla/ gesla-explorer build-catalog
```

**Recommended:** prebuild the derived Parquet data so the server never parses
raw text files (important for containers whose disk is ephemeral):

```bash
gesla-explorer build-derived --workers 8 --output ./derived-build
aws s3 sync ./derived-build s3://your-bucket/gesla/derived/
```

Repeat `build-catalog` (and `build-derived` + sync) whenever station files
change, then restart the service.

**Reusing the public GESLA bucket.** The GESLA-4.1 files are already published
in a bucket under the `v4-1/` prefix, behind the CloudFront distribution
`https://d2lyy96te42c83.cloudfront.net/`. Two consequences:

- With `"public_url"` set on the `gesla4` collection (see
  [DATA.md](DATA.md#collections)), single-file downloads and URL lists go
  straight to CloudFront. The application only serves the merged records and
  ZIP archives.
- The application can read the release from that bucket instead of keeping a
  second copy: set `GESLA_S3_PREFIX` to empty, use `"path": "v4-1"` for the
  `gesla4` collection, and upload only `catalog/`, `manifests/`, the merged
  records and `derived/` next to it. Its read-only role then needs access to
  those prefixes as well as `v4-1/*`.

## 2. Permissions

The running application needs **read-only** access to the prefix. Attach this
policy to the task/instance role (replace `your-bucket` and `gesla`):

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": "s3:ListBucket",
      "Resource": "arn:aws:s3:::your-bucket",
      "Condition": {"StringLike": {"s3:prefix": ["gesla/*"]}}
    },
    {
      "Effect": "Allow",
      "Action": "s3:GetObject",
      "Resource": "arn:aws:s3:::your-bucket/gesla/*"
    }
  ]
}
```

`s3:ListBucket` is needed so that a missing object is reported as "not
found" rather than "access denied". Download links are presigned with the
same role, so they are valid only while the role's temporary credentials are;
the default link lifetime (`GESLA_PRESIGN_EXPIRY_S=3600`) is well within that.
Credentials are never configured in the application: boto3 uses the role.

## 3. Build and run the container

```bash
docker build -t gesla-explorer .

docker run -p 8000:8000 \
  -e GESLA_STORAGE=s3 \
  -e GESLA_S3_BUCKET=your-bucket \
  -e GESLA_S3_PREFIX=gesla/ \
  -e AWS_REGION=us-east-1 \
  gesla-explorer
```

To serve a local data folder instead (for example on a single server), mount
it read-only: `-v /data/GESLA_stations:/app/GESLA_stations:ro`.

The image runs as a non-root user, listens on port 8000, logs to stdout and
has a health check on `GET /api/health`.

## 4. Hosting options on AWS

| Option | Notes |
| --- | --- |
| **Single EC2 instance** (Docker, behind an ALB or a reverse proxy with TLS) | Simplest to reason about; a persistent disk keeps the derived-data cache between restarts. Usually the lowest cost for steady, modest traffic. |
| **App Runner** | Fully managed: build from ECR, automatic TLS and scaling. Disk is ephemeral, so prebuild derived data in S3. |
| **ECS on Fargate** behind an ALB | Managed containers with more control over networking and scaling. Disk is ephemeral, so prebuild derived data in S3. |

Lambda is not a good fit: the scientific Python stack is large and cold starts
would be slow.

Use the AWS Pricing Calculator for current prices. The main cost drivers are
the always-on compute, outbound data transfer for downloads (reduced by the
compressed ZIP archives), and S3 storage for about 75 GB of station files (the
full GESLA-4.1 release, about 55 GB, plus about 19 GB of merged records) and a
smaller volume of derived Parquet data.

### Sizing

- Start with **2 workers × 4 threads** (`gunicorn --workers 2 --threads 4`) on
  a machine with **2 vCPU / 2 GB RAM**.
- Memory per worker is dominated by the in-memory station cache
  (`GESLA_STATION_CACHE_ITEMS`, default 16). An hourly table takes roughly
  10 MB for a 30-year record and 30 MB for a century-long one.
- CPU is used briefly per request (tens to hundreds of milliseconds for a
  statistics report). Parsing a raw file takes 1–7 s, which is why prebuilt
  derived data is recommended.
- Long downloads are streamed; gunicorn's `gthread` workers keep them alive
  regardless of `--timeout`.

## 5. Reverse proxy, TLS and path prefix

Behind a load balancer or reverse proxy, set `GESLA_PROXY_FIX=1` (enabled by
default in the Docker image) so the app sees the original scheme, host and
client address. To serve the app under a sub-path such as `/gesla/`, have the
proxy send `X-Forwarded-Prefix: /gesla`; the front end uses relative URLs, so
nothing else changes. Link to the app with a trailing slash (`/gesla/`).

## 6. CDN (optional, recommended for public traffic)

CloudFront in front of the service can serve most read traffic without
reaching the container:

| Path | Caching |
| --- | --- |
| `/static/*` | cache (1 hour or more) |
| `/api/layers*`, `.../stations`, `.../summary`, `.../timeseries`, `.../analysis` | cache, **including all query strings** in the cache key; responses carry `ETag` and `Cache-Control: max-age=3600` |
| `/api/.../downloads/*` (POST), `/api/health`, `/` | do not cache |

Enable compression at the edge, or let the origin's gzip responses pass
through.

## 7. Embedding in another website

- **Same domain, sub-path** (e.g. `https://example.org/gesla/`): mount behind
  the site's reverse proxy as described above. No CORS needed.
- **iframe**: `<iframe src="https://data.example.org/gesla/" ...>`. The app sets
  no frame-blocking headers; add a `Content-Security-Policy: frame-ancestors`
  header at the proxy to restrict which sites may embed it.
- **API from another origin**: set `GESLA_CORS_ORIGINS=https://example.org`.
  A custom page can point the bundled front end at a remote API with
  `window.GESLA_EXPLORER_CONFIG = { apiBase: "https://data.example.org/gesla/api/" }`
  (see `static/js/config.js` for all front-end options, including basemaps).

## 8. Security checklist

- Bucket private; application role read-only on the data prefix.
- `GESLA_ENV=production`; never run the Flask development server in production.
- TLS terminated at the load balancer or CDN.
- Request bodies are capped at 1 MB; chart requests (`GESLA_POINT_LIMIT`) and
  bulk downloads (`GESLA_MAX_BULK_STATIONS`, `GESLA_MAX_BULK_GB`) are limited.
- Add rate limiting (for example AWS WAF rate-based rules) on
  `/api/*/downloads/*` for a public deployment.
- Station ids are only ever looked up in the catalogs; request input never
  becomes a file path or S3 key.
- Keep dependencies updated (`pip install -U -r requirements.txt`, rebuild the
  image).

## 9. Operations

- **Health**: `GET /api/health` returns `{"status": "ok", ...}`.
- **Logs**: application and gunicorn access logs go to stdout.
- **Configuration check**: `docker run --rm <env vars> gesla-explorer gesla-explorer check`.
- **Data updates**: rebuild catalogs (and derived data), then restart or roll
  the service; new catalogs are read at start-up.
- **Basemap tiles** are loaded by the browser from public tile services (see
  `static/js/config.js`). For heavy traffic, review the providers' terms or use
  your own tile service.
