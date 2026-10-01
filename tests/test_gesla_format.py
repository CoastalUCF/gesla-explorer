from datetime import datetime

from conftest import ALPHA

from gesla_explorer.data import gesla_format
from gesla_explorer.data.gesla_format import parse_header_lines, read_header
from gesla_explorer.storage import LocalStorage


def test_parse_header_lines_types_and_quirks():
    header = parse_header_lines([
        "# FORMAT VERSION 5.0 Web: https://gesla.org Email: gesla.help@gmail.com",
        "# SITE NAME Aberdeen",
        "# CONTRIBUTOR British Oceanographic Data Centre",
        "# CONTRIBUTOR WEBSITE ",
        "# ORGINATOR British Oceanographic Data Centre",
        "# LATITUDE      57.14402800",
        "# LONGITUDE     -2.08022200",
        "# START DATE/TIME 1930/01/01 00:00:00",
        "# NUMBER OF YEARS 78",
        "# NOTE merged from 2 records",
        "# COLUMN 1 Date yyyy/mm/dd",
    ])
    assert header["format_version"] == "5.0"
    assert header["site_name"] == "Aberdeen"
    assert header["contributor"] == "British Oceanographic Data Centre"
    assert header["contributor_website"] is None
    assert header["originator"] == "British Oceanographic Data Centre"
    assert header["latitude"] == 57.144028
    assert header["longitude"] == -2.080222
    assert header["start_date"] == datetime(1930, 1, 1)
    assert header["number_of_years"] == 78
    assert header["note"] == "merged from 2 records"


def test_malformed_values_become_none():
    header = parse_header_lines(["# LATITUDE abc", "# START DATE/TIME not-a-date"])
    assert header["latitude"] is None
    assert header["start_date"] is None


def test_read_header_with_ranged_reads(data_root, monkeypatch):
    storage = LocalStorage(data_root)
    # Force several growing reads to make sure a header spanning chunks is handled.
    monkeypatch.setattr(gesla_format, "_INITIAL_HEADER_BYTES", 64)
    header = read_header(storage, f"stations/{ALPHA}")
    assert header["site_name"] == "Alpha"
    assert header["gauge_type"] == "Coastal"
    assert header["note"] == "Synthetic record for automated tests"
