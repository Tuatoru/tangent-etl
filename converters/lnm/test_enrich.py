import io
import os
import tempfile
import unittest
import urllib.error
from unittest.mock import patch

import geopandas as gpd
import pandas as pd
from shapely.geometry import LineString, Point, Polygon

from converters.lnm.cli import download_sources, run_batch
from converters.lnm.enrich import enrich
from converters.lnm.script import convert_layer_batch, load_sources_config, resolve_target_layer


class LnmEnrichTests(unittest.TestCase):
    def test_filters_approved_and_parses_llnr_action_and_restricted(self):
        gdf = gpd.GeoDataFrame(
            {
                "MSI_UID": [101, 102, 103],
                "ESRI_OID": [1, 2, 3],
                "ATU": [8, 8, 14],
                "TITLE": ["Buoy 2 Discontinued", "Draft Notice", "Gunnery Exercise"],
                "STATUS": ["Approved", "Draft", "Approved"],
                "MSI_GROUP": ["ATON", "ATON", "General"],
                "SUB_CATEGORY": ["ATON Changes", "ATON Changes", "Naval Activity"],
                "TYPE": [None, None, "Naval Gunnery Exercises"],
                "PRIMARY_LIGHT_LIST_NUMBER": [None, 19800.0, None],
                "DESCRIPTION": [
                    "LLNR: 19795.5; Action: DISCONTINUE; Buoy removed.",
                    "LLNR: 19800; Action: ESTABLISH",
                    "Live firing danger zone active.",
                ],
                "geometry": [
                    Point(-71.895, 41.328),
                    Point(-71.900, 41.330),
                    Polygon([(-71.9, 41.3), (-71.8, 41.3), (-71.8, 41.4), (-71.9, 41.4)]),
                ],
            },
            crs="EPSG:4326",
        )

        out = enrich(gdf)
        self.assertEqual(len(out), 2)

        first = out.iloc[0]
        self.assertAlmostEqual(first["llnr"], 19795.5)
        self.assertEqual(first["action"], "DISCONTINUE")
        self.assertEqual(first["modification_status"], "Discontinued")
        self.assertEqual(first["notice_category"], "ATON Changes")
        self.assertFalse(bool(first["is_restricted"]))
        self.assertEqual(first["district_code"], "D08")
        self.assertEqual(first["district_name"], "District 8 (Gulf Coast & Western Rivers)")

        second = out.iloc[1]
        self.assertTrue(pd.isna(second["llnr"]))
        self.assertEqual(second["modification_status"], "Modified")
        self.assertEqual(second["notice_category"], "Naval Gunnery Exercises")
        self.assertTrue(bool(second["is_restricted"]))
        self.assertEqual(second["district_code"], "D14")
        self.assertEqual(second["district_name"], "District 14 (Hawaii & Pacific)")

    def test_normalizes_all_null_columns_and_merges_mixed_geometries(self):
        with tempfile.TemporaryDirectory() as tmp:
            p1 = os.path.join(tmp, "bridge_1.geojson")
            p2 = os.path.join(tmp, "bridgePoly_1.geojson")
            out_pq = os.path.join(tmp, "lnm", "layer=BRIDGES", "data.parquet")

            g1 = gpd.GeoDataFrame(
                {
                    "MSI_UID": [1],
                    "STATUS": ["Approved"],
                    "MSI_GROUP": ["Bridges"],
                    "SUB_CATEGORY": ["Bridge Closure"],
                    "DESCRIPTION": ["Action: ESTABLISH temporary bridge fender light"],
                    "DECIMAL_LONGITUDE": [None],
                    "DECIMAL_LATITUDE": [None],
                    "geometry": [LineString([(-71.96, 41.35), (-71.95, 41.35)])],
                },
                crs="EPSG:4326",
            )
            g2 = gpd.GeoDataFrame(
                {
                    "MSI_UID": [2],
                    "STATUS": ["Approved"],
                    "MSI_GROUP": ["Bridges"],
                    "SUB_CATEGORY": ["Security Zone"],
                    "DESCRIPTION": ["Closed waters under bridge span."],
                    "geometry": [
                        Polygon([(-71.96, 41.35), (-71.95, 41.35), (-71.95, 41.36), (-71.96, 41.36)])
                    ],
                },
                crs="EPSG:4326",
            )
            g1.to_file(p1, driver="GeoJSON")
            g2.to_file(p2, driver="GeoJSON")

            written = convert_layer_batch([p1, p2], out_pq, status_callback=lambda _: None)
            self.assertEqual(written, 2)

            loaded = gpd.read_parquet(out_pq)
            self.assertEqual(len(loaded), 2)
            self.assertEqual(str(loaded["AID_UID"].dtype), "Int64")
            self.assertEqual(str(loaded["CREATE_DATE"].dtype), "Int64")
            self.assertEqual(str(loaded["MODIFIED_DATE"].dtype), "Int64")
            self.assertEqual(str(loaded["llnr"].dtype), "float64")
            self.assertEqual(str(loaded["is_restricted"].dtype), "bool")
            self.assertEqual(str(loaded["is_private"].dtype), "bool")
            self.assertEqual(loaded.iloc[0]["modification_status"], "NewlyAdded")
            self.assertTrue(bool(loaded.iloc[1]["is_restricted"]))

    def test_config_maps_actionable_sources_and_excludes_buoys(self):
        cfg = load_sources_config()
        self.assertEqual(resolve_target_layer("discFedAid_1.geojson", cfg), "ATON_CHANGES")
        self.assertEqual(resolve_target_layer("discfedaid_2.geojson", cfg), "ATON_CHANGES")
        self.assertEqual(resolve_target_layer("tmpChange_1.geojson", cfg), "ATON_CHANGES")
        self.assertEqual(resolve_target_layer("hazNav_1.geojson", cfg), "HAZARDS")
        self.assertEqual(resolve_target_layer("safeZone_1.geojson", cfg), "OPERATIONS")
        self.assertEqual(resolve_target_layer("bridgePoly_1.geojson", cfg), "BRIDGES")
        self.assertEqual(resolve_target_layer("marEvent_1.geojson", cfg), "MARINE_EVENTS")
        self.assertNotIn("Buoys 1.geojson", cfg["sources"])
        self.assertNotIn("Discrepant Federal Aids Corrected 1.geojson", cfg["sources"])

    def test_preserves_event_date_ranges_across_epoch_ms_and_iso_strings(self):
        gdf = gpd.GeoDataFrame(
            {
                "MSI_UID": [201, 202],
                "STATUS": ["Approved", "Approved"],
                "SUB_CATEGORY": ["Marine Events", "Discrepant Federal Aids"],
                "TITLE": ["Junior Optimist Race", "Light Extinguished"],
                "BEGIN_DATE": [1746835200000, "2025-05-10T12:00:00Z"],
                "END_DATE": [1747008000000, None],
                "CREATE_DATE": [1746800000, "2025-05-09T00:00:00Z"],
                "MODIFIED_DATE": [1746900000000, None],
                "geometry": [Point(-71.9, 41.3), Point(-71.85, 41.32)],
            },
            crs="EPSG:4326",
        )
        out = enrich(gdf)
        for col in ("BEGIN_DATE", "END_DATE", "CREATE_DATE", "MODIFIED_DATE"):
            self.assertEqual(str(out[col].dtype), "Int64")
        self.assertEqual(out.iloc[0]["BEGIN_DATE"], 1746835200000)
        self.assertEqual(out.iloc[0]["END_DATE"], 1747008000000)
        self.assertEqual(out.iloc[0]["CREATE_DATE"], 1746800000000)
        self.assertEqual(out.iloc[0]["MODIFIED_DATE"], 1746900000000)
        self.assertEqual(out.iloc[1]["BEGIN_DATE"], 1746878400000)
        self.assertEqual(out.iloc[1]["CREATE_DATE"], 1746748800000)
        self.assertTrue(pd.isna(out.iloc[1]["END_DATE"]))
        self.assertTrue(pd.isna(out.iloc[1]["MODIFIED_DATE"]))

    def test_translates_colors_aid_category_authority_and_districts(self):
        gdf = gpd.GeoDataFrame(
            {
                "MSI_UID": [301, 302, 303, 304],
                "STATUS": ["Approved", "Approved", "Approved", "Approved"],
                "ATU": [1, 5, 8, 11],
                "COLOR": ["WBu", "BW", "WO", "N/A"],
                "DESCRIPTION_TYPE": ["ULB", "DBN", "LT", "DLT"],
                "AID_TYPE": ["FD", "PA", "CA", "FD"],
                "DESCRIPTION": [
                    "Buoy off station.",
                    "Daybeacon damaged.",
                    "Light extinguished.",
                    "Private aid:  FL2.5s, Non-lateral WO, 13ft on pile",
                ],
                "geometry": [
                    Point(-70.5, 42.3),
                    Point(-76.3, 36.8),
                    Point(-91.4, 28.4),
                    Point(-124.2, 40.7),
                ],
            },
            crs="EPSG:4326",
        )

        out = enrich(gdf)
        self.assertEqual(list(out.iloc[0]["structure_colors"]), ["White", "Blue"])
        self.assertEqual(list(out.iloc[1]["structure_colors"]), ["Black", "White"])
        self.assertEqual(list(out.iloc[2]["structure_colors"]), ["White", "Orange"])
        self.assertEqual(list(out.iloc[3]["structure_colors"]), [])

        self.assertEqual(list(out["aid_category"]), ["Buoy", "Daybeacon", "Light", "Light"])
        self.assertEqual(
            list(out["aid_authority"]),
            ["Federal", "Private", "Coast Guard / Cooperative", "Federal"],
        )
        self.assertEqual(list(out["is_private"]), [False, True, False, True])
        self.assertEqual(list(out["district_code"]), ["D01", "D05", "D08", "D11"])
        self.assertEqual(
            list(out["district_name"]),
            [
                "District 1 (New England)",
                "District 5 (Mid-Atlantic)",
                "District 8 (Gulf Coast & Western Rivers)",
                "District 11 (California)",
            ],
        )

    def test_extracts_effective_window_signal_summary_and_summary_clean(self):
        gdf = gpd.GeoDataFrame(
            {
                "MSI_UID": [401, 402, 403, 404],
                "STATUS": ["Approved", "Approved", "Approved", "Approved"],
                "DESCRIPTION": [
                    (
                        "ATON/ATON Changes\n\n"
                        "From: 2026-10-26 To: 2026-11-10\n\n"
                        "Location:\n33-52-57.180N/077-59-53.988W\n\n"
                        "Aid Name: Southport Range Outbound Precision Directional Light\n"
                        "LLNR: 30338\n\n"
                        "Action: CHANGE Light List Remark.\n"
                        "Iso G 2s 138° to 139°, F W on center line, Iso R 2s."
                    ),
                    (
                        "ATON/ATON Changes\n"
                        "From: 2026-10-27 To: 2026-11-09\n"
                        "Location:\n26-50-31.992N/096-58-48.000W\n"
                        "Aid Name: Shell-241-2\n"
                        "LLNR: Not Provided\n"
                        "Action: DISCONTINUE\n"
                        "Platform removed and site cleared."
                    ),
                    (
                        "ATON/ATON Changes\n\n"
                        "From: 2026-10-29 \n\n"
                        "Location:\n18-27-16.740N/066-06-23.220W\n\n"
                        "Aid Name: Revolution Wind WTG AE11\n"
                        "LLNR: 602.02\n\n"
                        "Action: ESTABLISH MRASS \n"
                        "The Marine Radio Activated Sound Signal (MRASS) will sound every 30 seconds."
                    ),
                    (
                        "ATON/ATON Changes\n"
                        "From: 2026-11-05 To: 2027-03-05\n"
                        "Location:\n40-44-24.636N/124-13-33.912W\n"
                        "Aid Name: Hookton Channel Light 6\n"
                        "LLNR: 8310\n"
                        'Action: RENAME - Hookton Channel Light 6 is now "Hookton Channel Lighted Buoy 6" '
                        "with a flashing characteristic of FL R 2.5S 3M."
                    ),
                ],
                "geometry": [
                    Point(-77.99, 33.88),
                    Point(-96.98, 26.84),
                    Point(-71.06, 41.22),
                    Point(-124.22, 40.74),
                ],
            },
            crs="EPSG:4326",
        )

        out = enrich(gdf)
        self.assertEqual(out.iloc[0]["effective_window_text"], "2026-10-26 to 2026-11-10")
        self.assertEqual(out.iloc[0]["signal_summary"], "Iso G 2s; F W; Iso R 2s")
        self.assertEqual(
            out.iloc[0]["summary_clean"],
            "Action: CHANGE Light List Remark.; Iso G 2s 138° to 139°, F W on center line, Iso R 2s.",
        )

        self.assertEqual(out.iloc[1]["effective_window_text"], "2026-10-27 to 2026-11-09")
        self.assertTrue(pd.isna(out.iloc[1]["signal_summary"]))
        self.assertEqual(
            out.iloc[1]["summary_clean"],
            "Action: DISCONTINUE; Platform removed and site cleared.",
        )

        self.assertEqual(out.iloc[2]["effective_window_text"], "From 2026-10-29")
        self.assertEqual(
            out.iloc[2]["signal_summary"],
            "Marine Radio Activated Sound Signal (MRASS)",
        )
        self.assertEqual(
            out.iloc[2]["summary_clean"],
            "Action: ESTABLISH MRASS; The Marine Radio Activated Sound Signal (MRASS) will sound every 30 seconds.",
        )

        self.assertEqual(out.iloc[3]["signal_summary"], "FL R 2.5S")

    def test_cli_skips_404_optional_shards_and_matches_case_insensitively(self):
        with tempfile.TemporaryDirectory() as tmp:
            in_dir = os.path.join(tmp, "in")
            out_dir = os.path.join(tmp, "out")
            os.makedirs(in_dir, exist_ok=True)

            sample = gpd.GeoDataFrame(
                {
                    "MSI_UID": [501],
                    "STATUS": ["Approved"],
                    "DESCRIPTION": ["LLNR: 1234; Buoy adrift."],
                    "geometry": [Point(-71.0, 42.0)],
                },
                crs="EPSG:4326",
            )
            sample.to_file(os.path.join(in_dir, "discfedaid_1.geojson"), driver="GeoJSON")

            counts = run_batch(input_dir=in_dir, output_root=out_dir)
            self.assertEqual(counts, {"ATON_CHANGES": 1})

            def fake_urlopen(req, timeout=30.0):
                url = req.full_url
                if url.endswith("_2.geojson") or url.endswith("_3.geojson"):
                    raise urllib.error.HTTPError(url, 404, "Not Found", hdrs=None, fp=None)
                return io.BytesIO(b'{"type":"FeatureCollection","features":[]}')

            with patch("converters.lnm.cli.urllib.request.urlopen", side_effect=fake_urlopen):
                dl_dir = os.path.join(tmp, "dl")
                download_sources(
                    {
                        "discFedAid_1.geojson": "ATON_CHANGES",
                        "discFedAid_2.geojson": "ATON_CHANGES",
                        "discFedAid_3.geojson": "ATON_CHANGES",
                    },
                    "https://example.invalid",
                    dl_dir,
                )
                self.assertTrue(os.path.isfile(os.path.join(dl_dir, "discFedAid_1.geojson")))
                self.assertFalse(os.path.exists(os.path.join(dl_dir, "discFedAid_2.geojson")))
                self.assertFalse(os.path.exists(os.path.join(dl_dir, "discFedAid_3.geojson")))


if __name__ == "__main__":
    unittest.main()