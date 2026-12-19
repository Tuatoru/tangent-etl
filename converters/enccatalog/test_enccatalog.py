import io
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

import geopandas as gpd
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
from shapely.geometry import MultiPolygon, Polygon

from converters.enccatalog.cli import main as cli_main
from converters.enccatalog.parser import parse_enc_catalog_bytes
from converters.enccatalog.script import ENC_CATALOG_URL, convert, download_catalog

SAMPLE_CATALOG_XML = b"""<?xml version="1.0" encoding="utf-8"?>
<DS_Series xmlns:gmd="http://www.isotc211.org/2005/gmd"
           xmlns:gco="http://www.isotc211.org/2005/gco"
           xmlns:gml="http://www.opengis.net/gml/3.2">
  <composedOf>
    <DS_DataSet>
      <has>
        <gmd:MD_Metadata>
          <gmd:dateStamp>
            <gco:DateTime>2026-05-10T14:22:00</gco:DateTime>
          </gmd:dateStamp>
          <gmd:identificationInfo>
            <gmd:MD_DataIdentification>
              <gmd:citation>
                <gmd:CI_Citation>
                  <gmd:title>
                    <gco:CharacterString>US1EEZ1M</gco:CharacterString>
                  </gmd:title>
                  <gmd:alternateTitle>
                    <gco:CharacterString>U.S. Exclusive Economic Zone</gco:CharacterString>
                  </gmd:alternateTitle>
                  <gmd:date>
                    <gmd:CI_Date>
                      <gmd:date>
                        <gco:Date>2026-04-15</gco:Date>
                      </gmd:date>
                      <gmd:dateType>
                        <gmd:CI_DateTypeCode codeListValue="revision">revision</gmd:CI_DateTypeCode>
                      </gmd:dateType>
                    </gmd:CI_Date>
                  </gmd:date>
                  <gmd:date>
                    <gmd:CI_Date>
                      <gmd:date>
                        <gco:Date>2025-11-01</gco:Date>
                      </gmd:date>
                      <gmd:dateType>
                        <gmd:CI_DateTypeCode codeListValue="publication">publication</gmd:CI_DateTypeCode>
                      </gmd:dateType>
                    </gmd:CI_Date>
                  </gmd:date>
                  <gmd:edition>
                    <gco:CharacterString>12</gco:CharacterString>
                  </gmd:edition>
                </gmd:CI_Citation>
              </gmd:citation>
              <gmd:status>
                <gmd:MD_ProgressCode codeListValue="completed">completed</gmd:MD_ProgressCode>
              </gmd:status>
              <gmd:descriptiveKeywords>
                <gmd:MD_Keywords>
                  <gmd:keyword><gco:CharacterString>coast guard district: 11</gco:CharacterString></gmd:keyword>
                  <gmd:keyword><gco:CharacterString>coast guard district: 14</gco:CharacterString></gmd:keyword>
                  <gmd:keyword><gco:CharacterString>state: CA</gco:CharacterString></gmd:keyword>
                  <gmd:keyword><gco:CharacterString>state: PO</gco:CharacterString></gmd:keyword>
                  <gmd:keyword><gco:CharacterString>region: 08</gco:CharacterString></gmd:keyword>
                </gmd:MD_Keywords>
              </gmd:descriptiveKeywords>
              <gmd:spatialResolution>
                <gmd:MD_Resolution>
                  <gmd:equivalentScale>
                    <gmd:MD_RepresentativeFraction>
                      <gmd:denominator>
                        <gco:Integer>5000000</gco:Integer>
                      </gmd:denominator>
                    </gmd:MD_RepresentativeFraction>
                  </gmd:equivalentScale>
                </gmd:MD_Resolution>
              </gmd:spatialResolution>
            </gmd:MD_DataIdentification>
          </gmd:identificationInfo>
          <gmd:distributionInfo>
            <gmd:MD_Distribution>
              <gmd:transferOptions>
                <gmd:MD_DigitalTransferOptions>
                  <gmd:transferSize>
                    <gco:Real>12.75</gco:Real>
                  </gmd:transferSize>
                  <gmd:onLine>
                    <gmd:CI_OnlineResource>
                      <gmd:linkage>
                        <gmd:URL>https://charts.noaa.gov/ENCs/US1EEZ1M.zip</gmd:URL>
                      </gmd:linkage>
                      <gmd:description>
                        <gco:CharacterString>zipfile date and time: 2026-04-16T08:15:30Z</gco:CharacterString>
                      </gmd:description>
                    </gmd:CI_OnlineResource>
                  </gmd:onLine>
                </gmd:MD_DigitalTransferOptions>
              </gmd:transferOptions>
            </gmd:MD_Distribution>
          </gmd:distributionInfo>
        </gmd:MD_Metadata>
      </has>
      <has>
        <gmd:MD_Metadata>
          <gmd:dateStamp>
            <gco:DateTime>2026-05-10T14:22:00</gco:DateTime>
          </gmd:dateStamp>
          <gmd:identificationInfo>
            <gmd:MD_DataIdentification>
              <gmd:citation>
                <gmd:CI_Citation>
                  <gmd:title>
                    <gco:CharacterString>US3HA11M</gco:CharacterString>
                  </gmd:title>
                  <gmd:alternateTitle>
                    <gco:CharacterString>Hawaiian Islands</gco:CharacterString>
                  </gmd:alternateTitle>
                  <gmd:date>
                    <gmd:CI_Date>
                      <gmd:date>
                        <gco:DateTime>2026-03-20T00:00:00</gco:DateTime>
                      </gmd:date>
                      <gmd:dateType>
                        <gmd:CI_DateTypeCode codeListValue="revision">revision</gmd:CI_DateTypeCode>
                      </gmd:dateType>
                    </gmd:CI_Date>
                  </gmd:date>
                  <gmd:edition>
                    <gco:CharacterString>24</gco:CharacterString>
                  </gmd:edition>
                </gmd:CI_Citation>
              </gmd:citation>
              <gmd:status>
                <gmd:MD_ProgressCode codeListValue="completed">completed</gmd:MD_ProgressCode>
              </gmd:status>
              <gmd:descriptiveKeywords>
                <gmd:MD_Keywords>
                  <gmd:keyword><gco:CharacterString>coast guard district: 14</gco:CharacterString></gmd:keyword>
                  <gmd:keyword><gco:CharacterString>state: HI</gco:CharacterString></gmd:keyword>
                </gmd:MD_Keywords>
              </gmd:descriptiveKeywords>
              <gmd:spatialResolution>
                <gmd:MD_Resolution>
                  <gmd:equivalentScale>
                    <gmd:MD_RepresentativeFraction>
                      <gmd:denominator>
                        <gco:Integer>600000</gco:Integer>
                      </gmd:denominator>
                    </gmd:MD_RepresentativeFraction>
                  </gmd:equivalentScale>
                </gmd:MD_Resolution>
              </gmd:spatialResolution>
              <gmd:extent>
                <gmd:EX_Extent>
                  <gmd:geographicElement>
                    <gmd:EX_BoundingPolygon>
                      <gmd:polygon>
                        <gml:Polygon gml:id="panel1">
                          <gml:exterior>
                            <gml:LinearRing>
                              <gml:pos>38.4 -153.6</gml:pos>
                              <gml:pos>38.4 -152.0</gml:pos>
                              <gml:pos>39.2 -152.0</gml:pos>
                              <gml:pos>39.2 -153.6</gml:pos>
                              <gml:pos>38.4 -153.6</gml:pos>
                            </gml:LinearRing>
                          </gml:exterior>
                        </gml:Polygon>
                      </gmd:polygon>
                    </gmd:EX_BoundingPolygon>
                  </gmd:geographicElement>
                </gmd:EX_Extent>
              </gmd:extent>
            </gmd:MD_DataIdentification>
          </gmd:identificationInfo>
          <gmd:distributionInfo>
            <gmd:MD_Distribution>
              <gmd:transferOptions>
                <gmd:MD_DigitalTransferOptions>
                  <gmd:transferSize>
                    <gco:Real>4.2</gco:Real>
                  </gmd:transferSize>
                  <gmd:onLine>
                    <gmd:CI_OnlineResource>
                      <gmd:linkage>
                        <gmd:URL>https://charts.noaa.gov/ENCs/US3HA11M.zip</gmd:URL>
                      </gmd:linkage>
                      <gmd:description>
                        <gco:CharacterString>zipfile date and time: 2026-03-21T03:00:00Z</gco:CharacterString>
                      </gmd:description>
                    </gmd:CI_OnlineResource>
                  </gmd:onLine>
                </gmd:MD_DigitalTransferOptions>
              </gmd:transferOptions>
            </gmd:MD_Distribution>
          </gmd:distributionInfo>
        </gmd:MD_Metadata>
      </has>
      <has>
        <gmd:MD_Metadata>
          <gmd:dateStamp>
            <gco:DateTime>2026-05-10T14:22:00</gco:DateTime>
          </gmd:dateStamp>
          <gmd:identificationInfo>
            <gmd:MD_DataIdentification>
              <gmd:citation>
                <gmd:CI_Citation>
                  <gmd:title>
                    <gco:CharacterString>US2AK95M</gco:CharacterString>
                  </gmd:title>
                  <gmd:alternateTitle>
                    <gco:CharacterString>Aleutian Islands West</gco:CharacterString>
                  </gmd:alternateTitle>
                  <gmd:edition>
                    <gco:CharacterString>9</gco:CharacterString>
                  </gmd:edition>
                </gmd:CI_Citation>
              </gmd:citation>
              <gmd:status>
                <gmd:MD_ProgressCode codeListValue="completed">completed</gmd:MD_ProgressCode>
              </gmd:status>
              <gmd:descriptiveKeywords>
                <gmd:MD_Keywords>
                  <gmd:keyword><gco:CharacterString>coast guard district: 17</gco:CharacterString></gmd:keyword>
                  <gmd:keyword><gco:CharacterString>state: AK</gco:CharacterString></gmd:keyword>
                  <gmd:keyword><gco:CharacterString>region: 16</gco:CharacterString></gmd:keyword>
                </gmd:MD_Keywords>
              </gmd:descriptiveKeywords>
              <gmd:spatialResolution>
                <gmd:MD_Resolution>
                  <gmd:equivalentScale>
                    <gmd:MD_RepresentativeFraction>
                      <gmd:denominator>
                        <gco:Integer>1000000</gco:Integer>
                      </gmd:denominator>
                    </gmd:MD_RepresentativeFraction>
                  </gmd:equivalentScale>
                </gmd:MD_Resolution>
              </gmd:spatialResolution>
              <gmd:extent>
                <gmd:EX_Extent>
                  <gmd:geographicElement>
                    <gmd:EX_BoundingPolygon>
                      <gmd:polygon>
                        <gml:Polygon gml:id="west1">
                          <gml:exterior>
                            <gml:LinearRing>
                              <gml:pos>51.5 -208.1364404</gml:pos>
                              <gml:pos>51.5 -189.068585</gml:pos>
                              <gml:pos>53.0 -189.068585</gml:pos>
                              <gml:pos>53.0 -208.1364404</gml:pos>
                              <gml:pos>51.5 -208.1364404</gml:pos>
                            </gml:LinearRing>
                          </gml:exterior>
                        </gml:Polygon>
                      </gmd:polygon>
                    </gmd:EX_BoundingPolygon>
                  </gmd:geographicElement>
                </gmd:EX_Extent>
              </gmd:extent>
              <gmd:extent>
                <gmd:EX_Extent>
                  <gmd:geographicElement>
                    <gmd:EX_BoundingPolygon>
                      <gmd:polygon>
                        <gml:Polygon gml:id="west2">
                          <gml:exterior>
                            <gml:LinearRing>
                              <gml:pos>54.0 -185.0</gml:pos>
                              <gml:pos>54.0 -179.0</gml:pos>
                              <gml:pos>55.0 -179.0</gml:pos>
                              <gml:pos>55.0 -185.0</gml:pos>
                              <gml:pos>54.0 -185.0</gml:pos>
                            </gml:LinearRing>
                          </gml:exterior>
                        </gml:Polygon>
                      </gmd:polygon>
                    </gmd:EX_BoundingPolygon>
                  </gmd:geographicElement>
                </gmd:EX_Extent>
              </gmd:extent>
            </gmd:MD_DataIdentification>
          </gmd:identificationInfo>
          <gmd:distributionInfo>
            <gmd:MD_Distribution>
              <gmd:transferOptions>
                <gmd:MD_DigitalTransferOptions>
                  <gmd:transferSize>
                    <gco:Real>8.5</gco:Real>
                  </gmd:transferSize>
                  <gmd:onLine>
                    <gmd:CI_OnlineResource>
                      <gmd:linkage>
                        <gmd:URL>https://charts.noaa.gov/ENCs/US2AK95M.zip</gmd:URL>
                      </gmd:linkage>
                      <gmd:description>
                        <gco:CharacterString>zipfile date and time: 2026-05-01T00:00:00Z</gco:CharacterString>
                      </gmd:description>
                    </gmd:CI_OnlineResource>
                  </gmd:onLine>
                </gmd:MD_DigitalTransferOptions>
              </gmd:transferOptions>
            </gmd:MD_Distribution>
          </gmd:distributionInfo>
        </gmd:MD_Metadata>
      </has>
    </DS_DataSet>
  </composedOf>
</DS_Series>
"""

EMPTY_LISTS_CATALOG_XML = b"""<?xml version="1.0" encoding="utf-8"?>
<DS_Series xmlns:gmd="http://www.isotc211.org/2005/gmd"
           xmlns:gco="http://www.isotc211.org/2005/gco"
           xmlns:gml="http://www.opengis.net/gml/3.2">
  <composedOf>
    <DS_DataSet>
      <has>
        <gmd:MD_Metadata>
          <gmd:identificationInfo>
            <gmd:MD_DataIdentification>
              <gmd:citation>
                <gmd:CI_Citation>
                  <gmd:title><gco:CharacterString>US5NY10M</gco:CharacterString></gmd:title>
                </gmd:CI_Citation>
              </gmd:citation>
              <gmd:extent>
                <gmd:EX_Extent>
                  <gmd:geographicElement>
                    <gmd:EX_BoundingPolygon>
                      <gmd:polygon>
                        <gml:Polygon>
                          <gml:exterior>
                            <gml:LinearRing>
                              <gml:pos>40.5 -74.1</gml:pos>
                              <gml:pos>40.5 -74.0</gml:pos>
                              <gml:pos>40.6 -74.0</gml:pos>
                              <gml:pos>40.6 -74.1</gml:pos>
                              <gml:pos>40.5 -74.1</gml:pos>
                            </gml:LinearRing>
                          </gml:exterior>
                        </gml:Polygon>
                      </gmd:polygon>
                    </gmd:EX_BoundingPolygon>
                  </gmd:geographicElement>
                </gmd:EX_Extent>
              </gmd:extent>
            </gmd:MD_DataIdentification>
          </gmd:identificationInfo>
        </gmd:MD_Metadata>
      </has>
    </DS_DataSet>
  </composedOf>
</DS_Series>
"""


class EncCatalogTests(unittest.TestCase):
    def test_parses_null_extent_single_panel_multipanel_antimeridian_and_metadata(self):
        records = parse_enc_catalog_bytes(SAMPLE_CATALOG_XML)
        self.assertEqual(len(records), 3)

        eez, ha, ak = records

        # 1. Cell without <extent> is preserved with geometry=None and precomputed spatial flags
        self.assertEqual(eez["cell_name"], "US1EEZ1M")
        self.assertEqual(eez["usage_band"], 1)
        self.assertEqual(eez["usage_band_name"], "Overview")
        self.assertEqual(eez["title"], "U.S. Exclusive Economic Zone")
        self.assertEqual(eez["edition"], "12")
        self.assertEqual(eez["progress_status"], "completed")
        self.assertEqual(eez["revision_date"], "2026-04-15")
        self.assertEqual(eez["publication_date"], "2025-11-01")
        self.assertEqual(eez["catalog_timestamp_utc"], "2026-05-10T14:22:00")
        self.assertEqual(eez["scale_denominator"], 5000000)
        self.assertEqual(eez["coast_guard_districts"], ["11", "14"])
        self.assertEqual(eez["states"], ["CA", "PO"])
        self.assertEqual(eez["regions"], ["08"])
        self.assertEqual(
            eez["download_url"], "https://charts.noaa.gov/ENCs/US1EEZ1M.zip"
        )
        self.assertEqual(eez["zip_timestamp_utc"], "2026-04-16T08:15:30Z")
        self.assertAlmostEqual(eez["transfer_size_mb"], 12.75)
        self.assertFalse(eez["has_geometry"])
        self.assertEqual(eez["panel_count"], 0)
        self.assertFalse(eez["crosses_antimeridian"])
        self.assertIsNone(eez["min_lon"])
        self.assertIsNone(eez["geometry"])

        # 2. Single-panel Polygon with (lat, lon) -> (lon, lat) coordinate swap and bbox/centroid
        self.assertEqual(ha["cell_name"], "US3HA11M")
        self.assertEqual(ha["usage_band"], 3)
        self.assertEqual(ha["usage_band_name"], "Coastal")
        self.assertEqual(ha["revision_date"], "2026-03-20")
        self.assertIsNone(ha["publication_date"])
        self.assertEqual(ha["regions"], [])
        self.assertTrue(ha["has_geometry"])
        self.assertEqual(ha["panel_count"], 1)
        self.assertFalse(ha["crosses_antimeridian"])
        self.assertAlmostEqual(ha["min_lon"], -153.6)
        self.assertAlmostEqual(ha["min_lat"], 38.4)
        self.assertAlmostEqual(ha["max_lon"], -152.0)
        self.assertAlmostEqual(ha["max_lat"], 39.2)
        self.assertAlmostEqual(ha["centroid_lon"], -152.8)
        self.assertAlmostEqual(ha["centroid_lat"], 38.8)
        self.assertIsInstance(ha["geometry"], Polygon)
        self.assertEqual(ha["geometry"].bounds, (-153.6, 38.4, -152.0, 39.2))
        self.assertIn((-153.6, 38.4), list(ha["geometry"].exterior.coords))

        # 3. Multi-panel MultiPolygon crossing -180 longitude (-208.1364404)
        self.assertEqual(ak["cell_name"], "US2AK95M")
        self.assertEqual(ak["usage_band"], 2)
        self.assertEqual(ak["usage_band_name"], "General")
        self.assertTrue(ak["has_geometry"])
        self.assertEqual(ak["panel_count"], 2)
        self.assertTrue(ak["crosses_antimeridian"])
        self.assertIsInstance(ak["geometry"], MultiPolygon)
        self.assertEqual(len(ak["geometry"].geoms), 2)
        self.assertAlmostEqual(ak["min_lon"], -208.1364404)
        self.assertAlmostEqual(ak["max_lon"], -179.0)

    def test_geoparquet_1_0_0_schema_sorting_and_empty_list_string_types(self):
        with tempfile.TemporaryDirectory() as tmp:
            xml_path = os.path.join(tmp, "ENCProdCat_19115.xml")
            out_root = os.path.join(tmp, "output")
            with open(xml_path, "wb") as f:
                f.write(SAMPLE_CATALOG_XML)

            count = convert(
                input_path=xml_path,
                output_root=out_root,
                status_callback=lambda _: None,
            )
            self.assertEqual(count, 3)

            parquet_path = os.path.join(
                out_root, "enccatalog", "enc_catalog.parquet"
            )
            self.assertTrue(os.path.isfile(parquet_path))

            # Verify GeoParquet 1.0.0 footer metadata
            meta = pq.read_metadata(parquet_path)
            self.assertIn(b"geo", meta.metadata)
            geo_meta = json.loads(meta.metadata[b"geo"].decode("utf-8"))
            self.assertEqual(geo_meta["version"], "1.0.0")
            geom_col = geo_meta["columns"][geo_meta["primary_column"]]
            self.assertEqual(geom_col["encoding"], "WKB")

            # Verify PyArrow schema types
            arrow_schema = pq.read_schema(parquet_path)
            for col in (
                "cell_name",
                "usage_band_name",
                "title",
                "edition",
                "progress_status",
                "revision_date",
                "publication_date",
                "catalog_timestamp_utc",
                "download_url",
                "zip_timestamp_utc",
            ):
                self.assertTrue(
                    pa.types.is_string(arrow_schema.field(col).type),
                    f"Expected string type for {col}",
                )

            for col in ("usage_band", "scale_denominator", "panel_count"):
                self.assertEqual(arrow_schema.field(col).type, pa.int64())

            for col in (
                "transfer_size_mb",
                "min_lon",
                "min_lat",
                "max_lon",
                "max_lat",
                "centroid_lon",
                "centroid_lat",
            ):
                self.assertEqual(arrow_schema.field(col).type, pa.float64())

            for col in ("has_geometry", "crosses_antimeridian"):
                self.assertEqual(arrow_schema.field(col).type, pa.bool_())

            for col in ("coast_guard_districts", "states", "regions"):
                ftype = arrow_schema.field(col).type
                self.assertTrue(pa.types.is_list(ftype))
                self.assertTrue(pa.types.is_string(ftype.value_type))

            # Verify sorted order (usage_band ascending: 1, 2, 3) and round-trip geometries
            loaded = gpd.read_parquet(parquet_path)
            self.assertEqual(len(loaded), 3)
            self.assertEqual(loaded.crs.to_epsg(), 4326)
            self.assertEqual(
                list(loaded["cell_name"]), ["US1EEZ1M", "US2AK95M", "US3HA11M"]
            )
            self.assertEqual(list(loaded["usage_band"]), [1, 2, 3])
            self.assertEqual(list(loaded["has_geometry"]), [False, True, True])
            self.assertEqual(list(loaded["panel_count"]), [0, 2, 1])
            self.assertEqual(list(loaded["crosses_antimeridian"]), [False, True, False])
            self.assertIsNone(loaded.iloc[0]["geometry"])
            self.assertTrue(pd.isna(loaded.iloc[0]["min_lon"]))
            self.assertIsInstance(loaded.iloc[1]["geometry"], MultiPolygon)
            self.assertIsInstance(loaded.iloc[2]["geometry"], Polygon)
            self.assertEqual(list(loaded.iloc[0]["coast_guard_districts"]), ["11", "14"])

            # Verify empty list columns are explicitly list<string> (not list<null>)
            empty_xml = os.path.join(tmp, "empty_lists.xml")
            empty_pq = os.path.join(tmp, "empty_lists.parquet")
            with open(empty_xml, "wb") as f:
                f.write(EMPTY_LISTS_CATALOG_XML)
            convert(
                input_path=empty_xml,
                output_path=empty_pq,
                status_callback=lambda _: None,
            )
            empty_schema = pq.read_schema(empty_pq)
            for col in ("coast_guard_districts", "states", "regions"):
                ftype = empty_schema.field(col).type
                self.assertTrue(pa.types.is_list(ftype))
                self.assertTrue(
                    pa.types.is_string(ftype.value_type),
                    f"Expected list<string> for empty {col}, got {ftype}",
                )

    def test_download_catalog_and_cli_execution(self):
        seen_headers = {}
        seen_urls = []

        def fake_urlopen(req, timeout=60.0):
            seen_urls.append(req.full_url)
            seen_headers.update({k.lower(): v for k, v in req.header_items()})
            return io.BytesIO(SAMPLE_CATALOG_XML)

        with tempfile.TemporaryDirectory() as tmp:
            in_dir = os.path.join(tmp, "in")
            out_root = os.path.join(tmp, "out")

            with patch(
                "converters.enccatalog.script.urllib.request.urlopen",
                side_effect=fake_urlopen,
            ):
                saved_xml = download_catalog(
                    input_dir=in_dir,
                    status_callback=lambda _: None,
                )
                self.assertTrue(os.path.isfile(saved_xml))
                self.assertEqual(seen_urls[0], ENC_CATALOG_URL)
                self.assertEqual(seen_headers.get("user-agent"), "tangent-etl/1.0")

                argv = [
                    "cli.py",
                    "--download",
                    "--input-dir",
                    in_dir,
                    "--output-root",
                    out_root,
                ]
                with patch.object(sys, "argv", argv):
                    cli_main()

            out_pq = os.path.join(out_root, "enccatalog", "enc_catalog.parquet")
            self.assertTrue(os.path.isfile(out_pq))
            loaded = gpd.read_parquet(out_pq)
            self.assertEqual(len(loaded), 3)


if __name__ == "__main__":
    unittest.main()