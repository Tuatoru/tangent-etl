import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
from unittest.mock import patch

import geopandas as gpd
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
from shapely.geometry import Point

from converters.stations.cli import main as cli_main
from converters.stations.parser import (
    deduplicate_station_records,
    parse_coops_stations_bytes,
)
from converters.stations.script import (
    COOPS_CURRENT_STATIONS_URL,
    COOPS_TIDE_STATIONS_URL,
    build_geodataframe,
    convert,
    download_stations,
)

SAMPLE_TIDE_JSON = json.dumps(
    {
        "count": 4,
        "stations": [
            {
                "id": "8461490",
                "name": "New London",
                "state": "CT",
                "type": "R",
                "lat": 41.3614,
                "lng": -72.0900,
            },
            {
                "id": "8461490",
                "name": "New London Duplicate",
                "state": "CT",
                "type": "R",
                "lat": 41.3614,
                "lng": -72.0900,
            },
            {
                "id": "8443970",
                "name": "Boston",
                "state": "MA",
                "type": "R",
                "lat": "42.3539",
                "lon": "-71.0503",
            },
            {
                "id": "BAD99",
                "name": "Invalid Coords",
                "lat": "invalid",
                "lng": -71.0,
            },
        ],
    }
).encode("utf-8")

SAMPLE_CURRENT_JSON = json.dumps(
    {
        "count": 2,
        "stations": [
            {
                "id": "act2561",
                "name": "Little Narragansett Bay entrance",
                "state": "ct",
                "type": "S",
                "lat": 41.3180,
                "lng": -71.8830,
            },
            {
                "id": "ACT101",
                "name": "The Race",
                "state": None,
                "type": "R",
                "lat": 41.2200,
                "lng": -72.0400,
            },
        ],
    }
).encode("utf-8")


class CoopsStationsEtlTests(unittest.TestCase):
    def test_parses_tide_and_current_payloads_dedups_and_normalizes_fields(self):
        tide_recs = parse_coops_stations_bytes(SAMPLE_TIDE_JSON, "tide")
        curr_recs = parse_coops_stations_bytes(SAMPLE_CURRENT_JSON, "current")
        combined = deduplicate_station_records(tide_recs + curr_recs)

        self.assertEqual(len(tide_recs), 2)
        self.assertEqual(len(curr_recs), 2)
        self.assertEqual(len(combined), 4)

        by_key = {(r["station_kind"], r["station_id"]): r for r in combined}

        nl = by_key[("tide", "8461490")]
        self.assertEqual(nl["name"], "New London")
        self.assertEqual(nl["state"], "CT")
        self.assertEqual(nl["station_type"], "R")
        self.assertAlmostEqual(nl["lat"], 41.3614)
        self.assertAlmostEqual(nl["lon"], -72.0900)
        self.assertIsInstance(nl["geometry"], Point)
        self.assertAlmostEqual(nl["geometry"].x, -72.0900)
        self.assertAlmostEqual(nl["geometry"].y, 41.3614)

        bos = by_key[("tide", "8443970")]
        self.assertAlmostEqual(bos["lat"], 42.3539)
        self.assertAlmostEqual(bos["lon"], -71.0503)

        lnb = by_key[("current", "ACT2561")]
        self.assertEqual(lnb["state"], "CT")
        self.assertEqual(lnb["station_type"], "S")

        race = by_key[("current", "ACT101")]
        self.assertIsNone(race["state"])
        self.assertEqual(race["station_type"], "R")

    def test_geoparquet_1_0_0_schema_sorting_and_empty_frame(self):
        empty_gdf = build_geodataframe([])
        self.assertTrue(empty_gdf.empty)
        self.assertEqual(empty_gdf.crs.to_epsg(), 4326)

        with tempfile.TemporaryDirectory() as tmp:
            tide_json = os.path.join(tmp, "coops_tide_stations.json")
            curr_json = os.path.join(tmp, "coops_current_stations.json")
            out_root = os.path.join(tmp, "out")
            with open(tide_json, "wb") as f:
                f.write(SAMPLE_TIDE_JSON)
            with open(curr_json, "wb") as f:
                f.write(SAMPLE_CURRENT_JSON)

            count = convert(
                input_path=tmp,
                output_root=out_root,
                status_callback=lambda _: None,
            )
            self.assertEqual(count, 4)

            parquet_path = os.path.join(out_root, "stations", "coops_stations.parquet")
            self.assertTrue(os.path.isfile(parquet_path))

            meta = pq.read_metadata(parquet_path)
            self.assertIn(b"geo", meta.metadata)
            geo_meta = json.loads(meta.metadata[b"geo"].decode("utf-8"))
            self.assertEqual(geo_meta["version"], "1.0.0")
            geom_col = geo_meta["columns"][geo_meta["primary_column"]]
            self.assertEqual(geom_col["encoding"], "WKB")

            arrow_schema = pq.read_schema(parquet_path)
            for col in ("station_id", "name", "state", "station_kind", "station_type"):
                self.assertTrue(pa.types.is_string(arrow_schema.field(col).type))
            for col in ("lat", "lon"):
                self.assertEqual(arrow_schema.field(col).type, pa.float64())

            loaded = gpd.read_parquet(parquet_path)
            self.assertEqual(loaded.crs.to_epsg(), 4326)
            self.assertEqual(
                list(zip(loaded["station_kind"], loaded["station_id"])),
                [
                    ("current", "ACT101"),
                    ("current", "ACT2561"),
                    ("tide", "8443970"),
                    ("tide", "8461490"),
                ],
            )
            self.assertTrue(pd.isna(loaded.iloc[0]["state"]))
            self.assertEqual(loaded.iloc[3]["state"], "CT")

    def test_download_stations_atomic_cleanup_and_cli_execution(self):
        seen_urls: list[str] = []
        seen_headers: dict[str, str] = {}

        def fake_urlopen(req, timeout=30.0):
            seen_urls.append(req.full_url)
            seen_headers.update({k.lower(): v for k, v in req.header_items()})
            if "type=tidepredictions" in req.full_url:
                return io.BytesIO(SAMPLE_TIDE_JSON)
            if "type=currentpredictions" in req.full_url:
                return io.BytesIO(SAMPLE_CURRENT_JSON)
            raise AssertionError(f"Unexpected URL: {req.full_url}")

        with tempfile.TemporaryDirectory() as tmp:
            in_dir = os.path.join(tmp, "in")
            out_root = os.path.join(tmp, "out")

            with patch(
                "converters.stations.script.urllib.request.urlopen",
                side_effect=fake_urlopen,
            ):
                tide_path, curr_path = download_stations(
                    input_dir=in_dir,
                    status_callback=lambda _: None,
                )
                self.assertTrue(os.path.isfile(tide_path))
                self.assertTrue(os.path.isfile(curr_path))
                self.assertEqual(
                    seen_urls, [COOPS_TIDE_STATIONS_URL, COOPS_CURRENT_STATIONS_URL]
                )
                self.assertEqual(seen_headers.get("user-agent"), "tangent-etl/1.0")

                argv = [
                    "cli.py",
                    "--download",
                    "--input-dir",
                    in_dir,
                    "--output-root",
                    out_root,
                ]
                stdout_buf = io.StringIO()
                with patch.object(sys, "argv", argv), patch("sys.stdout", stdout_buf):
                    cli_main()

            self.assertIn("CO-OPS Stations ETL complete: 4 stations", stdout_buf.getvalue())
            out_pq = os.path.join(out_root, "stations", "coops_stations.parquet")
            self.assertTrue(os.path.isfile(out_pq))
            loaded = gpd.read_parquet(out_pq)
            self.assertEqual(len(loaded), 4)

        with tempfile.TemporaryDirectory() as tmp:
            with patch(
                "converters.stations.script.urllib.request.urlopen",
                side_effect=urllib.error.URLError("offline"),
            ):
                with self.assertRaises(urllib.error.URLError):
                    download_stations(
                        input_dir=tmp,
                        status_callback=lambda _: None,
                    )
            self.assertEqual(os.listdir(tmp), [])

        with tempfile.TemporaryDirectory() as tmp:
            with patch(
                "converters.stations.script.urllib.request.urlopen",
                return_value=io.BytesIO(b"<!DOCTYPE html><html></html>"),
            ):
                with self.assertRaises(ValueError):
                    download_stations(
                        input_dir=tmp,
                        status_callback=lambda _: None,
                    )
            self.assertEqual(os.listdir(tmp), [])


if __name__ == "__main__":
    unittest.main()