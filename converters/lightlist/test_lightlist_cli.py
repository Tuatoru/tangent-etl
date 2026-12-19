import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
from unittest.mock import patch

import geopandas as gpd
import pyarrow.parquet as pq

from converters.lightlist.cli import (
    DEFAULT_DISTRICTS,
    download_district_lightlist,
    main as cli_main,
    normalize_district,
    resolve_output_path,
    run_batch,
)


def _sample_lightlist_geojson(llnr: float, name: str, lon: float, lat: float) -> bytes:
    payload = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [lon, lat]},
                "properties": {
                    "ESRI_OID": 1001,
                    "LIGHT_LIST_NUMBER": llnr,
                    "NAME": name,
                    "DESCRIPTION_TYPE": "LB",
                    "AID_SUBTYPE": "FL",
                    "AID_TYPE": "FD",
                    "COLOR": "R",
                    "STRUCTURE_TYPE": "CONICAL",
                    "SOUND_EMITTER_TYPE": "BELL",
                    "REMARK": "Federal aid.",
                    "DECIMAL_LONGITUDE": lon,
                    "DECIMAL_LATITUDE": lat,
                },
            }
        ],
    }
    return json.dumps(payload).encode("utf-8")


class LightListCliTests(unittest.TestCase):
    def test_package_init_exports(self):
        import converters.lightlist as lightlist_pkg

        for name in (
            "convert",
            "download_district_lightlist",
            "enrich",
            "normalize_district",
            "resolve_output_path",
            "run_batch",
        ):
            self.assertTrue(hasattr(lightlist_pkg, name), f"Missing export: {name}")

    def test_normalize_district_valid_and_invalid(self):
        self.assertEqual(normalize_district(1), 1)
        self.assertEqual(normalize_district("1"), 1)
        self.assertEqual(normalize_district("d01"), 1)
        self.assertEqual(normalize_district("D14"), 14)
        self.assertEqual(normalize_district(" D05 "), 5)

        for bad in ("0", "D00", "abc", "../evil", "", "   ", 0, -3, True):
            with self.assertRaises(ValueError):
                normalize_district(bad)

    def test_resolve_output_path_district_and_fallback(self):
        self.assertEqual(
            resolve_output_path("/tmp/lightListD01_1.geojson", output_root="data/out"),
            "data/out/lightlist/layer=LIGHTLIST/district=D01/part=1/data.parquet",
        )
        self.assertEqual(
            resolve_output_path("lightListD05_2.json", output_root="data/out"),
            "data/out/lightlist/layer=LIGHTLIST/district=D05/part=2/data.parquet",
        )
        self.assertEqual(
            resolve_output_path(
                "Light List District 01_10.geojson", output_root="data/out"
            ),
            "data/out/lightlist/layer=LIGHTLIST/district=D01/part=10/data.parquet",
        )
        self.assertEqual(
            resolve_output_path("District 1_1.geojson", output_root="data/out"),
            "data/out/lightlist/layer=LIGHTLIST/district=D01/part=1/data.parquet",
        )
        self.assertEqual(
            resolve_output_path("/tmp/custom_aids.geojson", output_root="data/out"),
            "data/out/lightlist/layer=LIGHTLIST/file=custom_aids/data.parquet",
        )

    def test_download_district_lightlist_url_encoding_404_stop_and_cleanup(self):
        seen_urls: list[str] = []
        seen_headers: dict[str, str] = {}
        sample_bytes = _sample_lightlist_geojson(1234.0, "Lighted Buoy 2", -71.5, 41.3)

        def fake_urlopen(req, timeout=30.0):
            seen_urls.append(req.full_url)
            seen_headers.update({k.lower(): v for k, v in req.header_items()})
            if req.full_url.endswith("_2.geojson"):
                raise urllib.error.HTTPError(
                    req.full_url, 404, "Not Found", hdrs=None, fp=None
                )
            return io.BytesIO(sample_bytes)

        with tempfile.TemporaryDirectory() as tmp:
            with patch(
                "converters.lightlist.cli.urllib.request.urlopen",
                side_effect=fake_urlopen,
            ):
                paths = download_district_lightlist(
                    1,
                    input_dir=tmp,
                    status_callback=lambda _: None,
                )

            self.assertEqual(
                seen_urls,
                [
                    "https://navcen.uscg.gov/sites/default/files/msi/lightListD01_1.geojson",
                    "https://navcen.uscg.gov/sites/default/files/msi/lightListD01_2.geojson",
                ],
            )
            self.assertEqual(seen_headers.get("user-agent"), "tangent-etl/1.0")
            self.assertEqual(len(paths), 1)
            expected_file = os.path.join(tmp, "lightListD01_1.geojson")
            self.assertEqual(paths[0], expected_file)
            self.assertTrue(os.path.isfile(expected_file))
            self.assertEqual(os.listdir(tmp), ["lightListD01_1.geojson"])

        with tempfile.TemporaryDirectory() as tmp:
            with patch(
                "converters.lightlist.cli.urllib.request.urlopen",
                side_effect=urllib.error.URLError("offline"),
            ):
                with self.assertRaises(urllib.error.URLError):
                    download_district_lightlist(
                        5, input_dir=tmp, status_callback=lambda _: None
                    )
            self.assertEqual(os.listdir(tmp), [])

            with patch(
                "converters.lightlist.cli.urllib.request.urlopen",
                side_effect=urllib.error.HTTPError(
                    "https://navcen.uscg.gov/sites/default/files/msi/lightListD05_1.geojson",
                    404,
                    "Not Found",
                    hdrs=None,
                    fp=None,
                ),
            ):
                with self.assertRaises(urllib.error.HTTPError):
                    download_district_lightlist(
                        5, input_dir=tmp, status_callback=lambda _: None
                    )
            self.assertEqual(os.listdir(tmp), [])

    def test_cli_main_end_to_end_directory_conversion_to_geoparquet_1_0_0(self):
        with tempfile.TemporaryDirectory() as tmp:
            in_dir = os.path.join(tmp, "input")
            out_root = os.path.join(tmp, "output")
            os.makedirs(in_dir, exist_ok=True)

            with open(os.path.join(in_dir, "lightListD01_1.geojson"), "wb") as f:
                f.write(_sample_lightlist_geojson(100.0, "Point Judith Buoy 2", -71.48, 41.36))
            with open(os.path.join(in_dir, "custom_aids.geojson"), "wb") as f:
                f.write(_sample_lightlist_geojson(200.0, "Custom Light 4", -71.90, 41.32))

            argv = [
                "cli.py",
                "--input",
                in_dir,
                "--output-root",
                out_root,
            ]
            stdout_buf = io.StringIO()
            with (
                patch.object(sys, "argv", argv),
                patch("sys.stdout", stdout_buf),
            ):
                cli_main()

            self.assertIn("Light List ETL complete (2)", stdout_buf.getvalue())

            pq_district = os.path.join(
                out_root,
                "lightlist",
                "layer=LIGHTLIST",
                "district=D01",
                "part=1",
                "data.parquet",
            )
            pq_custom = os.path.join(
                out_root,
                "lightlist",
                "layer=LIGHTLIST",
                "file=custom_aids",
                "data.parquet",
            )
            self.assertTrue(os.path.isfile(pq_district))
            self.assertTrue(os.path.isfile(pq_custom))

            for pq_path in (pq_district, pq_custom):
                meta = pq.read_metadata(pq_path)
                self.assertIn(b"geo", meta.metadata)
                geo_meta = json.loads(meta.metadata[b"geo"].decode("utf-8"))
                self.assertEqual(geo_meta["version"], "1.0.0")
                geom_col = geo_meta["columns"][geo_meta["primary_column"]]
                self.assertEqual(geom_col["encoding"], "WKB")

                loaded = gpd.read_parquet(pq_path)
                self.assertEqual(len(loaded), 1)
                self.assertEqual(loaded.crs.to_epsg(), 4326)
                self.assertEqual(loaded.iloc[0]["aid_category"], "Buoy")
                self.assertEqual(loaded.iloc[0]["support_kind"], "FloatingBuoy")
                self.assertEqual(list(loaded.iloc[0]["structure_colors"]), ["Red"])
                self.assertEqual(loaded.iloc[0]["structure_shape"], "Conical (nun)")
                self.assertFalse(bool(loaded.iloc[0]["is_private"]))

    def test_download_defaults_and_cli_error_exits(self):
        with tempfile.TemporaryDirectory() as tmp:
            in_dir = os.path.join(tmp, "in")
            out_root = os.path.join(tmp, "out")
            os.makedirs(in_dir, exist_ok=True)

            stderr_no_args = io.StringIO()
            with (
                patch.object(sys, "argv", ["cli.py"]),
                patch("sys.stderr", stderr_no_args),
            ):
                with self.assertRaises(SystemExit) as ctx:
                    cli_main()
                self.assertEqual(ctx.exception.code, 2)
            self.assertIn(
                "At least one of --input, --download, or --districts",
                stderr_no_args.getvalue(),
            )

            stderr_empty = io.StringIO()
            with (
                patch.object(
                    sys,
                    "argv",
                    ["cli.py", "--input", in_dir, "--output-root", out_root],
                ),
                patch("sys.stderr", stderr_empty),
            ):
                with self.assertRaises(SystemExit) as ctx:
                    cli_main()
                self.assertEqual(ctx.exception.code, 1)
            self.assertIn(
                "no matching Light List GeoJSON files found",
                stderr_empty.getvalue(),
            )

            seen_districts: list[int] = []

            def fake_download(
                district, input_dir, base_url, status_callback=print
            ):
                seen_districts.append(district)
                path = os.path.join(input_dir, f"lightListD{district:02d}_1.geojson")
                os.makedirs(input_dir, exist_ok=True)
                with open(path, "wb") as f:
                    f.write(_sample_lightlist_geojson(float(district), "Aid", -71.0, 41.0))
                return [path]

            with (
                patch(
                    "converters.lightlist.cli.download_district_lightlist",
                    side_effect=fake_download,
                ),
                patch("converters.lightlist.cli.convert") as mock_convert,
            ):
                result = run_batch(
                    input_dir=in_dir,
                    output_root=out_root,
                    download=True,
                    status_callback=lambda _: None,
                )

            self.assertEqual(seen_districts, list(DEFAULT_DISTRICTS))
            self.assertEqual(mock_convert.call_count, len(DEFAULT_DISTRICTS))
            self.assertEqual(len(result), len(DEFAULT_DISTRICTS))


if __name__ == "__main__":
    unittest.main()