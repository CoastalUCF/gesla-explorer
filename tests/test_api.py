"""End-to-end API tests against the synthetic data folder."""
import csv
import gzip
import io
import json
import shutil
import zipfile

import pytest
from conftest import ALPHA, ALPHA_MERGED, BETA, make_settings

from gesla_explorer.app import create_app


def _error_code(response):
    return response.get_json()["error"]["code"]


def test_health_config_and_layers(client):
    assert client.get("/api/health").get_json()["status"] == "ok"
    config = client.get("/api/config").get_json()
    assert config["limits"]["max_bulk_stations"] == 250
    assert config["analysis_defaults"]["return_periods"] == [5, 10, 50, 100, 1000]
    layers = client.get("/api/layers").get_json()
    assert [layer["id"] for layer in layers["layers"]] == ["all", "dedup"]
    assert layers["default"] == "all"
    assert layers["citation"] == "Test citation."


def test_station_list_with_etag(client):
    response = client.get("/api/layers/all/stations")
    doc = response.get_json()
    assert doc["station_count"] == 3 and doc["fields"][0] == "id"
    etag = response.headers["ETag"]
    again = client.get("/api/layers/all/stations", headers={"If-None-Match": etag})
    assert again.status_code == 304


def test_unknown_layer_and_station(client):
    assert _error_code(client.get("/api/layers/nope/stations")) == "unknown_layer"
    response = client.get("/api/layers/all/stations/nope")
    assert response.status_code == 404 and _error_code(response) == "unknown_station"
    assert client.get(f"/api/layers/dedup/stations/{ALPHA}").status_code == 404  # not in that layer


def test_station_detail_and_summary(client):
    detail = client.get(f"/api/layers/all/stations/{ALPHA}").get_json()
    assert detail["station"]["name"] == "Alpha"
    assert detail["header"]["datum_information"] == "Chart datum"
    summary = client.get(f"/api/layers/all/stations/{ALPHA}/summary").get_json()
    assert summary["record"]["interval_minutes"] == 60
    assert summary["default_bucket"] == "month"


def test_timeseries_buckets_and_limits(client):
    monthly = client.get(f"/api/layers/all/stations/{ALPHA}/timeseries").get_json()
    assert monthly["bucket"] == "month" and monthly["n"] == 180

    too_many = client.get(f"/api/layers/all/stations/{ALPHA}/timeseries?bucket=hour")
    assert too_many.status_code == 400 and _error_code(too_many) == "too_many_points"

    window = client.get(
        f"/api/layers/all/stations/{ALPHA}/timeseries?bucket=hour&start=2010-01-01&end=2010-01-31"
    ).get_json()
    assert 700 <= window["n"] <= 744

    raw = client.get(
        f"/api/layers/all/stations/{BETA}/timeseries?bucket=raw&start=2019-06-01&end=2019-06-02"
    ).get_json()
    assert set(raw) >= {"t", "v"} and 80 <= raw["n"] <= 97

    assert _error_code(client.get(f"/api/layers/all/stations/{ALPHA}/timeseries?bucket=week")) \
        == "invalid_parameter"


def test_analysis_endpoint_and_gzip(client):
    url = f"/api/layers/all/stations/{ALPHA}/analysis?demean=annual&pot_percentile=99.5"
    response = client.get(url, headers={"Accept-Encoding": "gzip"})
    assert response.status_code == 200
    assert response.headers["Content-Encoding"] == "gzip"
    result = json.loads(gzip.decompress(response.data))
    assert result["reference"]["demean"] == "annual"
    assert [row["period"] for row in result["return_levels"]] == [5, 10, 50, 100, 1000]
    assert result["extremes"]["gev_bm"]["ok"] and result["extremes"]["gpd_pot"]["ok"]

    bad = client.get(f"/api/layers/all/stations/{ALPHA}/analysis?pot_percentile=10")
    assert bad.status_code == 400 and bad.get_json()["error"]["details"]["parameter"] == "pot_percentile"


def test_single_file_download(client, data_root):
    response = client.get(f"/api/layers/all/stations/{ALPHA}/file")
    assert response.status_code == 200
    assert response.data == (data_root / "stations" / ALPHA).read_bytes()
    response.close()


def test_zip_download_json_and_form(client, data_root):
    response = client.post("/api/layers/all/downloads/zip", json={"station_ids": [ALPHA, BETA]})
    assert response.status_code == 200 and response.mimetype == "application/zip"
    archive = zipfile.ZipFile(io.BytesIO(response.data))
    names = set(archive.namelist())
    assert names == {"README.txt", "stations.csv", f"all/{ALPHA}", f"all/{BETA}"}
    assert archive.read(f"all/{ALPHA}") == (data_root / "stations" / ALPHA).read_bytes()
    assert "Test citation." in archive.read("README.txt").decode()
    assert archive.read("stations.csv").decode("utf-8-sig").splitlines()[0].startswith("id,name")

    form = client.post("/api/layers/dedup/downloads/zip", data={"station_ids": f"{ALPHA_MERGED},{BETA}"})
    assert set(zipfile.ZipFile(io.BytesIO(form.data)).namelist()) >= {f"dedup/{ALPHA_MERGED}"}


def test_zip_download_validation(client):
    assert _error_code(client.post("/api/layers/all/downloads/zip", json={"station_ids": []})) \
        == "no_stations"
    assert _error_code(client.post("/api/layers/all/downloads/zip", json={"station_ids": ["x"]})) \
        == "unknown_stations"
    assert _error_code(client.post("/api/layers/all/downloads/zip", json={"station_ids": "x"})) \
        == "invalid_body"


@pytest.mark.parametrize("overrides, code", [
    ({"max_bulk_stations": 1}, "too_many_stations"),
    ({"max_bulk_bytes": 10}, "selection_too_large"),
])
def test_zip_download_limits(data_root, tmp_path, overrides, code):
    app = create_app(make_settings(data_root, tmp_path / "cache", **overrides))
    response = app.test_client().post("/api/layers/all/downloads/zip", json={"station_ids": [ALPHA, BETA]})
    assert response.status_code == 400 and _error_code(response) == code


def test_url_list(client):
    response = client.post("/api/layers/all/downloads/urls", json={"station_ids": [ALPHA, BETA]})
    lines = [line for line in response.get_data(as_text=True).splitlines() if not line.startswith("#")]
    assert lines == [
        f"http://localhost/api/layers/all/stations/{ALPHA}/file",
        f"http://localhost/api/layers/all/stations/{BETA}/file",
    ]


CDN = "https://cdn.example.org/v4-1/"


@pytest.fixture
def public_client(data_root, tmp_path):
    """The synthetic data with a public download URL on the 'main' collection only."""
    root = tmp_path / "data"
    shutil.copytree(data_root, root)
    config_path = root / "catalog" / "layers.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    config["collections"]["main"]["public_url"] = CDN
    config_path.write_text(json.dumps(config), encoding="utf-8")
    return create_app(make_settings(root, tmp_path / "cache")).test_client()


def test_public_url_downloads(public_client):
    client = public_client
    assert client.get("/api/config").get_json()["public_urls"] == {"main": CDN}

    redirect = client.get(f"/api/layers/all/stations/{ALPHA}/file")
    assert redirect.status_code == 302 and redirect.headers["Location"] == CDN + ALPHA
    assert client.get(f"/api/layers/all/stations/{ALPHA}").get_json()["public_url"] == CDN + ALPHA

    # Merged records have no public copy: still served by the app.
    local = client.get(f"/api/layers/dedup/stations/{ALPHA_MERGED}/file")
    assert local.status_code == 200
    local.close()
    assert client.get(f"/api/layers/dedup/stations/{ALPHA_MERGED}").get_json()["public_url"] is None

    text = client.post("/api/layers/dedup/downloads/urls",
                       json={"station_ids": [ALPHA_MERGED, BETA]}).get_data(as_text=True)
    assert [line for line in text.splitlines() if not line.startswith("#")] == [
        f"http://localhost/api/layers/dedup/stations/{ALPHA_MERGED}/file",
        CDN + BETA,
    ]
    assert "expire" not in text

    archive = zipfile.ZipFile(io.BytesIO(
        client.post("/api/layers/all/downloads/zip", json={"station_ids": [ALPHA]}).data))
    rows = list(csv.DictReader(io.StringIO(archive.read("stations.csv").decode("utf-8-sig"))))
    assert rows[0]["download_url"] == CDN + ALPHA


def test_index_page_and_cors(data_root, tmp_path, client):
    page = client.get("/")
    assert page.status_code == 200 and b"<html" in page.data.lower()
    page.close()

    app = create_app(make_settings(data_root, tmp_path / "c2", cors_origins=("https://example.org",)))
    cors_client = app.test_client()
    allowed = cors_client.get("/api/layers", headers={"Origin": "https://example.org"})
    assert allowed.headers["Access-Control-Allow-Origin"] == "https://example.org"
    denied = cors_client.get("/api/layers", headers={"Origin": "https://evil.example"})
    assert "Access-Control-Allow-Origin" not in denied.headers
    preflight = cors_client.options("/api/layers/all/downloads/zip",
                                    headers={"Origin": "https://example.org"})
    assert preflight.headers["Access-Control-Allow-Methods"] == "GET, POST, OPTIONS"


def test_app_starts_without_data(tmp_path):
    app = create_app(make_settings(tmp_path / "empty", tmp_path / "cache"))
    layers = app.test_client().get("/api/layers").get_json()
    assert layers["layers"] == [] and "layers.json" in layers["message"]
