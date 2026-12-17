import json
import os
import tempfile
import unittest
import zipfile

import geopandas as gpd
import pyarrow as pa
import pyarrow.parquet as pq
from shapely.geometry import Point, Polygon

from converters.coastpilot.parser import parse_coastpilot_xml_bytes
from converters.coastpilot.script import convert


SAMPLE_CHAPTER_XML = b"""<?xml version="1.0" encoding="utf-8"?>
<Book Number="2" Edition="56" ChapterNo="7" Title="Coast Pilot 2" Year="2027" Type="Chapter">
  <Chapter>
    <chapterTitle>Block Island Sound</chapterTitle>
    <chartHeader>Chart 13205</chartHeader>
    <paragraphHeader>Unlocated Intro</paragraphHeader>
    <paragraph>
      <paraIndex>(1)</paraIndex>
      <paraText>General overview with no coordinates in this section.</paraText>
    </paragraph>
    <paragraphHeader>Block Island North Reef</paragraphHeader>
    <paragraph>
      <paraIndex>(12)</paraIndex>
      <paraText><CP_B>Block Island North Reef</CP_B> (<CP_GEO_LOC lat_dec="41.2390" long_dec="-71.5787" feature_name="Block Island North Reef" feature_class="Bar" state_alpha="RI">41&#176;14.3'N., 71&#176;34.7'W.</CP_GEO_LOC>) extends N from <CP_INDEX TEXT="Sandy Point">Sandy Point</CP_INDEX>.</paraText>
    </paragraph>
    <paragraph>
      <paraIndex>(13)</paraIndex>
      <paraText>Strong tidal currents and shoaling occur across the <CP_ITALIC>reef</CP_ITALIC> during ebb. See <cfr reference="33 CFR 165">33 CFR 165</cfr>.</paraText>
    </paragraph>
    <paragraph>
      <paraIndex>(14)</paraIndex>
      <paraText>Anchorage area extends from <CP_GEO_LOC lat_dec="41.1800" long_dec="-71.5600" feature_name="Great Salt Pond" feature_class="Bay" state_alpha="RI">Great Salt Pond</CP_GEO_LOC> to <CP_GEO_LOC lat_dec="41.2100" long_dec="-71.5400" feature_name="Old Harbor" feature_class="Harbor" state_alpha="RI">Old Harbor</CP_GEO_LOC>.</paraText>
    </paragraph>
    <chartHeader>Chart 13212</chartHeader>
    <paragraph>
      <paraIndex>(15)</paraIndex>
      <paraText>New chart section before any coordinates are established.</paraText>
    </paragraph>
  </Chapter>
</Book>
"""


class CoastPilotTests(unittest.TestCase):
    def test_parses_geo_loc_inheritance_place_names_and_envelopes(self):
        records = parse_coastpilot_xml_bytes(SAMPLE_CHAPTER_XML, source_name="CPB2_C07.xml")

        # (1) and (15) are in sections with no coordinates yet, so only (12), (13), (14) remain
        self.assertEqual(len(records), 3)

        p12, p13, p14 = records

        self.assertEqual(p12["volume"], 2)
        self.assertEqual(p12["edition"], 56)
        self.assertEqual(p12["year"], 2027)
        self.assertEqual(p12["chapter_no"], 7)
        self.assertEqual(p12["chapter_title"], "Block Island Sound")
        self.assertEqual(p12["chart_header"], "Chart 13205")
        self.assertEqual(p12["section_header"], "Block Island North Reef")
        self.assertEqual(p12["para_index"], "(12)")
        self.assertEqual(p12["place_names"], ["Block Island North Reef"])
        self.assertEqual(p12["feature_classes"], ["Bar"])
        self.assertEqual(p12["state_alpha"], "RI")
        self.assertFalse(p12["is_inherited_loc"])
        self.assertIsInstance(p12["geometry"], Point)
        self.assertAlmostEqual(p12["geometry"].x, -71.5787)
        self.assertAlmostEqual(p12["geometry"].y, 41.2390)
        self.assertIn("Block Island North Reef", p12["text_clean"])
        self.assertIn("Sandy Point", p12["text_clean"])

        # Follow-up paragraph (13) inherits (12)'s coordinate and metadata
        self.assertEqual(p13["para_index"], "(13)")
        self.assertTrue(p13["is_inherited_loc"])
        self.assertIsInstance(p13["geometry"], Point)
        self.assertAlmostEqual(p13["geometry"].x, -71.5787)
        self.assertAlmostEqual(p13["geometry"].y, 41.2390)
        self.assertEqual(p13["place_names"], ["Block Island North Reef"])
        self.assertEqual(p13["feature_classes"], ["Bar"])
        self.assertEqual(p13["state_alpha"], "RI")
        self.assertEqual(
            p13["text_clean"],
            "Strong tidal currents and shoaling occur across the reef during ebb. See 33 CFR 165.",
        )

        # Multiple <CP_GEO_LOC> tags -> Polygon bounding envelope and ordered place_names
        self.assertEqual(p14["para_index"], "(14)")
        self.assertFalse(p14["is_inherited_loc"])
        self.assertIsInstance(p14["geometry"], Polygon)
        self.assertEqual(p14["place_names"], ["Great Salt Pond", "Old Harbor"])
        self.assertEqual(p14["feature_classes"], ["Bay", "Harbor"])
        self.assertEqual(p14["geometry"].bounds, (-71.56, 41.18, -71.54, 41.21))

    def test_zip_archive_conversion_and_geoparquet_1_0_0_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            zip_path = os.path.join(tmp, "CPB2_WEB.zip")
            out_root = os.path.join(tmp, "output")

            with zipfile.ZipFile(zip_path, "w") as zf:
                zf.writestr("CPB2_WEB/CPB2_C07.xml", SAMPLE_CHAPTER_XML)
                zf.writestr("CPB2_WEB/CPB2_FM.xml", b"<Book Number='2'><Chapter/></Book>")

            counts = convert(zip_path, output_root=out_root, status_callback=lambda _: None)
            self.assertEqual(counts, {2: 3})

            parquet_path = os.path.join(out_root, "coastpilot", "vol=2", "data.parquet")
            self.assertTrue(os.path.isfile(parquet_path))

            # Verify GeoParquet 1.0.0 footer and bbox metadata
            meta = pq.read_metadata(parquet_path)
            self.assertIn(b"geo", meta.metadata)
            geo_meta = json.loads(meta.metadata[b"geo"].decode("utf-8"))
            self.assertEqual(geo_meta["version"], "1.0.0")
            geom_col = geo_meta["columns"][geo_meta["primary_column"]]
            self.assertEqual(geom_col["encoding"], "WKB")
            self.assertIn("bbox", geom_col)
            self.assertEqual(len(geom_col["bbox"]), 4)
            self.assertAlmostEqual(geom_col["bbox"][0], -71.5787, places=4)
            self.assertAlmostEqual(geom_col["bbox"][1], 41.18, places=4)
            self.assertAlmostEqual(geom_col["bbox"][2], -71.54, places=4)
            self.assertAlmostEqual(geom_col["bbox"][3], 41.239, places=4)

            # Verify Arrow schema types
            arrow_schema = pq.read_schema(parquet_path)
            for col in ("volume", "edition", "year", "chapter_no"):
                self.assertEqual(arrow_schema.field(col).type, pa.int64())
            for col in (
                "chapter_title",
                "chart_header",
                "section_header",
                "para_index",
                "state_alpha",
                "text_clean",
            ):
                self.assertTrue(pa.types.is_string(arrow_schema.field(col).type))
            for col in ("place_names", "feature_classes"):
                field_type = arrow_schema.field(col).type
                self.assertTrue(pa.types.is_list(field_type))
                self.assertTrue(pa.types.is_string(field_type.value_type))
            self.assertEqual(arrow_schema.field("is_inherited_loc").type, pa.bool_())

            # Verify round-trip read via GeoPandas
            loaded = gpd.read_parquet(parquet_path)
            self.assertEqual(len(loaded), 3)
            self.assertEqual(loaded.crs.to_epsg(), 4326)
            self.assertEqual(list(loaded.iloc[2]["place_names"]), ["Great Salt Pond", "Old Harbor"])


if __name__ == "__main__":
    unittest.main()