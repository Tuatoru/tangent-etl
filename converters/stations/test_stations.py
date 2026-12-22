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
from converters.stations.parser import parse_ndbc_stations_bytes
from converters.stations.script import (
    NDBC_STATIONS_URL,
    build_geodataframe,
    convert,
    download_stations,
)

SAMPLE_STATIONS_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<stations created="2026-12-21T18:00:00UTC" count="5">
  <station id="ldlc3" lat="41.324" lon="-72.095" elev="4.2" name="New London Ledge Light, CT" owner="USCG" pgm="NOS/CO-OPS" type="fixed" met="y" currents="n" waterquality="n" dart="n" />
  <station id="44097" lat="40.967" lon="-71.126" name="Block Island, RI (202)" owner="CDIP" pgm="IOOS Partners" type="buoy" met="y" currents="n" waterquality="n" dart="n" />
  <station id="44402" lat="39.420" lon="-70.650" elev="0.0" name="DART Station 44402" owner="NDBC" pgm="Tsunami" type="dart" met="n" currents="n" waterquality="n" dart="y" />
  <station id="t0n110w" lat="0.0" lon="-110.0" name="TAO Array 0N 110W" owner="PMEL" pgm="TAO" type="tao" met="y" currents="y" waterquality="y" dart="n" />
  <station id="BAD99" lat="invalid" lon="-71.0" name="Broken Row" type="buoy" met="n" currents="n" waterquality="n" dart="n" />
</stations>
"""


class StationsEtlTests(unittest.TestCase):
    def test_package_init_exports(self):
        import converters.stations as stations_pkg

        for name in (
            "convert",
            "download_stations",
            "parse_ndbc_stations_bytes",
            "parse_ndbc_stations_xml",
        ):
            self.assertTrue(hasattr(stations_pkg, name), f"Missing export: {name}")

    def test_parses_station_types_missing_elev_and_flags(self):
        records = parse_ndbc_stations_bytes(SAMPLE_STATIONS_XML)
        self.assertEqual(len(records), 4)

        by_id = {rec["station_id"]: rec for rec in records}
        self.assertIn("LDLC3", by_id)
        self.assertIn("44097", by_id)
        self.assertIn("44402", by_id)
        self.assertIn("T0N110W", by_id)

        fixed = by_id["LDLC3"]
        self.assertEqual(fixed["station_type"], "fixed")
        self.assertAlmostEqual(fixed["lat"], 41.324)
        self.assertAlmostEqual(fixed["lon"], -72.095)
        self.assertAlmostEqual(fixed["elev_m"], 4.2)
        self.assertTrue(fixed["has_met"])
        self.assertFalse(fixed["has_currents"])
        self.assertFalse(fixed["has_waterquality"])
        self.assertFalse(fixed["is_dart"])
        self.assertIsInstance(fixed["geometry"], Point)
        self.assertAlmostEqual(fixed["geometry"].x, -72.095)
        self.assertAlmostEqual(fixed["geometry"].y, 41.324)

        buoy = by_id["44097"]
        self.assertEqual(buoy["station_type"], "buoy")
        self.assertIsNone(buoy["elev_m"])
        self.assertTrue(buoy["has_met"])

        dart = by_id["44402"]
        self.assertEqual(dart["station_type"], "dart")
        self.assertFalse(dart["has_met"])
        self.assertTrue(dart["is_dart"])

        tao = by_id["T0N110W"]
        self.assertEqual(tao["station_type"], "tao")
        self.assertTrue(tao["has_met"])
        self.assertTrue(tao["has_currents"])
        self.assertTrue(tao["has_waterquality"])

    def test_geoparquet_1_0_0_schema_sorting_and_empty_frame(self):
        empty_gdf = build_geodataframe([])
        self.assertTrue(empty_gdf.empty)
        self.assertEqual(empty_gdf.crs.to_epsg(), 4326)

        with tempfile.TemporaryDirectory() as tmp:
            xml_path = os.path.join(tmp, "activestations.xml")
            out_root = os.path.join(tmp, "out")
            with open(xml_path, "wb") as f:
                f.write(SAMPLE_STATIONS_XML)

            count = convert(
                input_path=xml_path,
                output_root=out_root,
                status_callback=lambda _: None,
            )
            self.assertEqual(count, 4)

            parquet_path = os.path.join(out_root, "stations", "stations.parquet")
            self.assertTrue(os.path.isfile(parquet_path))

            meta = pq.read_metadata(parquet_path)
            self.assertIn(b"geo", meta.metadata)
            geo_meta = json.loads(meta.metadata[b"geo"].decode("utf-8"))
            self.assertEqual(geo_meta["version"], "1.0.0")
            geom_col = geo_meta["columns"][geo_meta["primary_column"]]
            self.assertEqual(geom_col["encoding"], "WKB")

            arrow_schema = pq.read_schema(parquet_path)
            for col in ("station_id", "name", "owner", "pgm", "station_type"):
                self.assertTrue(pa.types.is_string(arrow_schema.field(col).type))
            for col in ("lat", "lon", "elev_m"):
                self.assertEqual(arrow_schema.field(col).type, pa.float64())
            for col in ("has_met", "has_currents", "has_waterquality", "is_dart"):
                self.assertEqual(arrow_schema.field(col).type, pa.bool_())

            loaded = gpd.read_parquet(parquet_path)
            self.assertEqual(loaded.crs.to_epsg(), 4326)
            self.assertEqual(
                list(loaded["station_id"]),
                ["44097", "44402", "LDLC3", "T0N110W"],
            )
            self.assertTrue(pd.isna(loaded.iloc[0]["elev_m"]))
            self.assertAlmostEqual(loaded.iloc[2]["elev_m"], 4.2)

    def test_download_stations_atomic_cleanup_and_cli_execution(self):
        seen_urls: list[str] = []
        seen_headers: dict[str, str] = {}

        def fake_urlopen(req, timeout=30.0):
            seen_urls.append(req.full_url)
            seen_headers.update({k.lower(): v for k, v in req.header_items()})
            return io.BytesIO(SAMPLE_STATIONS_XML)

        with tempfile.TemporaryDirectory() as tmp:
            in_dir = os.path.join(tmp, "in")
            out_root = os.path.join(tmp, "out")

            with patch(
                "converters.stations.script.urllib.request.urlopen",
                side_effect=fake_urlopen,
            ):
                saved_xml = download_stations(
                    input_dir=in_dir,
                    status_callback=lambda _: None,
                )
                self.assertTrue(os.path.isfile(saved_xml))
                self.assertEqual(seen_urls[0], NDBC_STATIONS_URL)
                self.assertTrue(seen_urls[0].endswith("/activestations.xml"))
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

            self.assertIn("NDBC Stations ETL complete: 4 stations", stdout_buf.getvalue())
            out_pq = os.path.join(out_root, "stations", "stations.parquet")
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