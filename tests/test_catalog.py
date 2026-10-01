import pytest
from conftest import ALPHA, ALPHA_MERGED, BETA, GAMMA

from gesla_explorer.data.catalog import FIELDS, load_catalogs
from gesla_explorer.data.layers import LayersConfigError, load_layers_config, parse_layers_config
from gesla_explorer.storage import LocalStorage


@pytest.fixture
def catalogs(data_root):
    storage = LocalStorage(data_root)
    return load_catalogs(storage, load_layers_config(storage))


def test_full_layer_lists_every_file(catalogs):
    catalog = catalogs["all"]
    assert [row[0] for row in catalog.rows] == sorted([ALPHA, BETA, GAMMA])
    alpha = catalog.record(ALPHA)
    assert alpha["name"] == "Alpha"
    assert alpha["lat"] == 10.0 and alpha["lon"] == 20.0
    assert alpha["start"] == "2005-01-01"
    assert alpha["bytes"] > 0
    assert alpha["badge"] is None
    assert catalog.total_bytes == sum(r[FIELDS.index("bytes")] for r in catalog.rows)


def test_manifest_layer_mixes_collections_and_cleans_names(catalogs):
    catalog = catalogs["dedup"]
    assert len(catalog) == 2
    merged = catalog.record(ALPHA_MERGED)
    assert merged["collection"] == "merged"
    assert merged["name"] == "Alpha"                 # "_AUTO" suffix stripped
    assert merged["contributor"] == "Test Agency"    # extracted by contributor_regex
    assert merged["badge"] == "Merged record"
    assert catalog.record(BETA)["collection"] == "main"
    assert catalog.record(GAMMA) is None


def test_payload_is_compact_json(catalogs):
    import json

    doc = json.loads(catalogs["all"].payload)
    assert doc["fields"] == list(FIELDS)
    assert doc["station_count"] == 3


@pytest.mark.parametrize("bad, message", [
    ({"collections": {}, "layers": []}, "collections"),
    ({"collections": {"a": "x"}, "layers": [{"id": "l", "collection": "zzz"}]}, "unknown collection"),
    ({"collections": {"a": "x"}, "layers": [{"id": "l"}]}, "exactly one"),
    ({"collections": {"a": "x"}, "layers": [{"id": "l", "collection": "a"},
                                            {"id": "l", "collection": "a"}]}, "duplicate"),
    ({"collections": {"a": "x"}, "layers": [{"id": "bad id", "collection": "a"}]}, "letters"),
    ({"collections": {"a": {"path": "x", "public_url": "ftp://host/"}},
      "layers": [{"id": "l", "collection": "a"}]}, "public_url"),
])
def test_invalid_layer_configs_are_rejected(bad, message):
    with pytest.raises(LayersConfigError, match=message):
        parse_layers_config(bad)


@pytest.mark.parametrize("public_url, expected", [
    (None, None),
    ("https://cdn.example.org/v4-1/", "https://cdn.example.org/v4-1/byu_tortue_%40_la-1-usa-usgs"),
    ("https://cdn.example.org/files/{id}?download=1",
     "https://cdn.example.org/files/byu_tortue_%40_la-1-usa-usgs?download=1"),
])
def test_public_url_for_encodes_station_id(public_url, expected):
    config = parse_layers_config({
        "collections": {"a": {"path": "x", "public_url": public_url}},
        "layers": [{"id": "l", "collection": "a"}],
    })
    assert config.collections["a"].public_url_for("byu_tortue_@_la-1-usa-usgs") == expected
