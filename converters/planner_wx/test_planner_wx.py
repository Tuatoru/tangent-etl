from datetime import datetime, timezone
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
from unittest.mock import patch

from converters.planner_wx.cli import (
    build_route_wx,
    build_waypoints,
    check_wind_against_current,
    main as cli_main,
)
from converters.planner_wx.observations import (
    NDBC_REALTIME_BASE_URL,
    fetch_station_observation,
    parse_station_observation_txt,
)

SAMPLE_BUOY_TXT = """#YY  MM DD hh mm WDIR WSPD GST  WVHT   DPD   APD MWD   PRES  ATMP  WTMP  DEWP  VIS PTDY  TIDE
#yr  mo dy hr mn degT m/s  m/s     m   sec   sec degT   hPa  degC  degC  degC  nmi  hPa    ft
2026 12 21 18 00 310  8.0 10.0   1.2   6.0   4.5 245 1021.4   4.2   8.9   1.1   MM   MM    MM
2026 12 21 17 50 305  7.5  9.5   1.1   5.8   4.4 240 1021.2   4.0   8.8   1.0   MM   MM    MM
"""

SAMPLE_FIXED_TXT = """#YY  MM DD hh mm WDIR WSPD GST  WVHT   DPD   APD MWD   PRES  ATMP  WTMP  DEWP  VIS PTDY  TIDE
#yr  mo dy hr mn degT m/s  m/s     m   sec   sec degT   hPa  degC  degC  degC  nmi  hPa    ft
2026 12 21 18 00 090  9.3 11.5    MM    MM    MM  MM 1018.0   6.0    MM    MM   MM   MM    MM
"""


class PlannerWxTests(unittest.TestCase):
    def test_package_init_exports(self):
        import converters.planner_wx as planner_pkg

        for name in (
            "KNOTS_PER_MPS",
            "NDBC_REALTIME_BASE_URL",
            "build_route_wx",
            "build_waypoints",
            "check_wind_against_current",
            "fetch_station_observation",
            "parse_station_observation_txt",
            "signed_angle_diff",
            "write_route_wx_atomic",
        ):
            self.assertTrue(hasattr(planner_pkg, name), f"Missing export: {name}")

    def test_build_waypoints_drops_departure_and_handles_short_and_long_legs(self):
        depart = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)

        # No origin -> Arrival only
        no_orig, no_orig_nm = build_waypoints(41.18, -71.56, 5.5, depart)
        self.assertEqual([w["name"] for w in no_orig], ["Arrival"])
        self.assertEqual(no_orig_nm, 0.0)

        # Short hop (<= 15 NM): Stonington (41.33, -71.91) -> Watch Hill / Fisher's (~8 NM)
        short_wps, short_nm = build_waypoints(
            41.25, -71.82, 5.5, depart, origin_lat=41.33, origin_lon=-71.91
        )
        self.assertLessEqual(short_nm, 15.0)
        self.assertEqual([w["name"] for w in short_wps], ["Arrival"])
        self.assertGreater(short_wps[0]["distance_nm"], 0.0)
        self.assertNotEqual(short_wps[0]["eta_utc"], "2026-12-21T12:00:00Z")

        # Longer coastal hop (> 15 NM): New London -> Block Island (~26.2 NM)
        long_wps, long_nm = build_waypoints(
            41.18, -71.56, 5.5, depart, origin_lat=41.35, origin_lon=-72.09
        )
        self.assertGreater(long_nm, 15.0)
        self.assertEqual([w["name"] for w in long_wps], ["Leg Midpoint", "Arrival"])

    def test_realtime_txt_parsing_unit_conversions_and_missing_wave_columns(self):
        buoy = parse_station_observation_txt(SAMPLE_BUOY_TXT, "44097")
        self.assertIsNotNone(buoy)
        assert buoy is not None
        self.assertEqual(buoy["station_id"], "44097")
        self.assertEqual(buoy["observed_at_utc"], "2026-12-21T18:00:00Z")
        self.assertAlmostEqual(buoy["wind_kt"], 15.6, places=1)
        self.assertAlmostEqual(buoy["gust_kt"], 19.4, places=1)
        self.assertEqual(buoy["wind_dir_deg"], 310)
        self.assertAlmostEqual(buoy["wave_height_ft"], 3.9, places=1)
        self.assertAlmostEqual(buoy["wave_period_sec"], 6.0, places=1)
        self.assertEqual(buoy["wave_dir_deg"], 245)
        self.assertAlmostEqual(buoy["pressure_hpa"], 1021.4, places=1)
        self.assertAlmostEqual(buoy["water_temp_f"], 48.0, places=1)
        self.assertAlmostEqual(buoy["air_temp_f"], 39.6, places=1)

        fixed = parse_station_observation_txt(SAMPLE_FIXED_TXT, "ldlc3")
        self.assertIsNotNone(fixed)
        assert fixed is not None
        self.assertEqual(fixed["station_id"], "LDLC3")
        self.assertAlmostEqual(fixed["wind_kt"], 18.1, places=1)
        self.assertEqual(fixed["wind_dir_deg"], 90)
        self.assertIsNone(fixed["wave_height_ft"])
        self.assertIsNone(fixed["wave_period_sec"])
        self.assertIsNone(fixed["wave_dir_deg"])
        self.assertIsNone(fixed["water_temp_f"])
        self.assertAlmostEqual(fixed["air_temp_f"], 42.8, places=1)

    def test_fetch_station_observation_headers_and_404(self):
        seen_urls: list[str] = []
        seen_headers: dict[str, str] = {}

        def fake_urlopen(req, timeout=15.0):
            seen_urls.append(req.full_url)
            seen_headers.update({k.lower(): v for k, v in req.header_items()})
            if req.full_url.endswith("/MISSING.txt"):
                raise urllib.error.HTTPError(
                    req.full_url, 404, "Not Found", hdrs=None, fp=None
                )
            return io.BytesIO(SAMPLE_BUOY_TXT.encode("utf-8"))

        with patch(
            "converters.planner_wx.observations.urllib.request.urlopen",
            side_effect=fake_urlopen,
        ):
            obs = fetch_station_observation(" 44097 ")
            missing = fetch_station_observation("MISSING")

        self.assertIsNotNone(obs)
        self.assertIsNone(missing)
        self.assertEqual(
            seen_urls,
            [
                f"{NDBC_REALTIME_BASE_URL}/44097.txt",
                f"{NDBC_REALTIME_BASE_URL}/MISSING.txt",
            ],
        )
        self.assertEqual(seen_headers.get("user-agent"), "tangent-etl/1.0")

    def test_wind_against_current_opposition_detection(self):
        currents = {
            "station_id": "ACT101",
            "station_name": "The Race",
            "events": [
                {
                    "time_utc": "2026-12-21T18:00:00Z",
                    "event_type": "EBB",
                    "speed_kt": 1.9,
                    "mean_flood_dir_deg": 295.0,
                    "mean_ebb_dir_deg": 88.0,
                }
            ],
        }
        eta = datetime(2026, 12, 21, 18, 15, tzinfo=timezone.utc)

        # Wind 090°T (FROM East, blowing West) directly opposes Ebb setting 088°T (TO East)
        hazard = check_wind_against_current(
            {"wind_kt": 18.0, "wind_dir_deg": 90}, currents, eta
        )
        self.assertIsNotNone(hazard)
        assert hazard is not None
        self.assertEqual(hazard["code"], "WIND_AGAINST_CURRENT")
        self.assertEqual(hazard["severity"], "AMBER")
        self.assertIn("090°T", hazard["message"])
        self.assertIn("088°T", hazard["message"])

        # Wind 270°T (FROM West, blowing East) moves WITH Ebb setting 088°T -> not flagged
        self.assertIsNone(
            check_wind_against_current(
                {"wind_kt": 18.0, "wind_dir_deg": 270}, currents, eta
            )
        )

    def test_marine_discussions_multi_wfo_single_waypoint_reuse_and_fault_isolation(self):
        wx_payload = {
            "hourly": {
                "time": ["2026-12-21T12:00", "2026-12-21T14:00", "2026-12-21T17:00"],
                "wind_speed_10m": [12.0, 14.0, 16.0],
                "wind_gusts_10m": [16.0, 18.0, 22.0],
                "wind_direction_10m": [210, 215, 220],
                "visibility": [18520, 18520, 18520],
            }
        }
        marine_payload = {
            "hourly": {
                "time": ["2026-12-21T12:00", "2026-12-21T14:00", "2026-12-21T17:00"],
                "wave_height": [0.8, 1.0, 1.2],
                "wave_period": [6.0, 6.5, 7.0],
                "wave_direction": [190, 195, 200],
            }
        }

        def fake_fetch_json(url, headers=None, timeout_sec=15.0):
            return marine_payload if "marine-api.open-meteo.com" in url else wx_payload

        okx_afd = {
            "wfo": "OKX",
            "office_name": "NWS New York, NY",
            "issued_utc": "2026-12-21T11:30:00Z",
            "marine_text": "SCA for Long Island Sound.",
        }
        box_afd = {
            "wfo": "BOX",
            "office_name": "NWS Boston/Norton, MA",
            "issued_utc": "2026-12-21T11:45:00Z",
            "marine_text": "Rough seas near Block Island.",
        }

        # 1. Multi-WFO route (> 15 NM -> Leg Midpoint + Arrival) uses origin for departure and dest for arrival
        seen_coords: list[tuple[float, float]] = []

        def fake_multi_afd(lat, lon):
            seen_coords.append((lat, lon))
            return (okx_afd, "ok") if len(seen_coords) == 1 else (box_afd, "ok")

        with (
            patch("converters.planner_wx.cli._fetch_json", side_effect=fake_fetch_json),
            patch("converters.planner_wx.cli.fetch_currents", return_value=(None, "unavailable")),
            patch("converters.planner_wx.cli.fetch_marine_discussion", side_effect=fake_multi_afd),
        ):
            multi_report = build_route_wx(
                origin_lat=41.35,
                origin_lon=-72.09,
                dest_lat=41.18,
                dest_lon=-71.56,
                depart_utc="2026-12-21T12:00:00Z",
            )

        self.assertEqual(seen_coords, [(41.35, -72.09), (41.18, -71.56)])
        self.assertEqual(multi_report["marine_discussions"]["departure"], okx_afd)
        self.assertEqual(multi_report["marine_discussions"]["arrival"], box_afd)
        self.assertEqual(multi_report["source_status"]["marine_discussions"], "ok")

        # 1b. Short hop (<= 15 NM, only Arrival in waypoints) still fetches both origin and dest AFDs
        short_coords: list[tuple[float, float]] = []

        def fake_short_afd(lat, lon):
            short_coords.append((lat, lon))
            return (okx_afd, "ok") if len(short_coords) == 1 else (box_afd, "ok")

        with (
            patch("converters.planner_wx.cli._fetch_json", side_effect=fake_fetch_json),
            patch("converters.planner_wx.cli.fetch_currents", return_value=(None, "unavailable")),
            patch("converters.planner_wx.cli.fetch_marine_discussion", side_effect=fake_short_afd),
        ):
            short_report = build_route_wx(
                origin_lat=41.32,
                origin_lon=-71.90,
                dest_lat=41.28,
                dest_lon=-71.75,
                depart_utc="2026-12-21T12:00:00Z",
            )

        self.assertEqual([w["name"] for w in short_report["waypoints"]], ["Arrival"])
        self.assertEqual(short_coords, [(41.32, -71.90), (41.28, -71.75)])
        self.assertEqual(short_report["marine_discussions"]["departure"], okx_afd)
        self.assertEqual(short_report["marine_discussions"]["arrival"], box_afd)
        self.assertEqual(short_report["source_status"]["marine_discussions"], "ok")

        # 2. Single-waypoint route (no origin) reuses departure_afd without duplicate calls
        with (
            patch("converters.planner_wx.cli._fetch_json", side_effect=fake_fetch_json),
            patch("converters.planner_wx.cli.fetch_currents", return_value=(None, "unavailable")),
            patch(
                "converters.planner_wx.cli.fetch_marine_discussion",
                return_value=(box_afd, "ok"),
            ) as mock_single_afd,
        ):
            single_report = build_route_wx(
                dest_lat=41.18,
                dest_lon=-71.56,
                depart_utc="2026-12-21T12:00:00Z",
            )

        mock_single_afd.assert_called_once_with(41.18, -71.56)
        self.assertEqual(single_report["marine_discussions"]["departure"], box_afd)
        self.assertEqual(single_report["marine_discussions"]["arrival"], box_afd)
        self.assertEqual(single_report["source_status"]["marine_discussions"], "ok")

        # 3. Fault isolation: departure exception does not block arrival or rest of report
        def fake_partial_err(lat, lon):
            if abs(lat - 41.18) < 0.01:
                return box_afd, "ok"
            raise urllib.error.URLError("OKX AFD timeout")

        with (
            patch("converters.planner_wx.cli._fetch_json", side_effect=fake_fetch_json),
            patch("converters.planner_wx.cli.fetch_currents", return_value=(None, "unavailable")),
            patch("converters.planner_wx.cli.fetch_marine_discussion", side_effect=fake_partial_err),
        ):
            partial_report = build_route_wx(
                origin_lat=41.35,
                origin_lon=-72.09,
                dest_lat=41.18,
                dest_lon=-71.56,
                depart_utc="2026-12-21T12:00:00Z",
            )

        self.assertIsNone(partial_report["marine_discussions"]["departure"])
        self.assertEqual(partial_report["marine_discussions"]["arrival"], box_afd)
        self.assertEqual(partial_report["source_status"]["marine_discussions"], "partial")
        self.assertIn("marine_discussion:departure", partial_report["source_errors"])

        # 4. Unavailable AFD returns (None, "unavailable") cleanly
        with (
            patch("converters.planner_wx.cli._fetch_json", side_effect=fake_fetch_json),
            patch("converters.planner_wx.cli.fetch_currents", return_value=(None, "unavailable")),
            patch(
                "converters.planner_wx.cli.fetch_marine_discussion",
                return_value=(None, "unavailable"),
            ),
        ):
            unavail_report = build_route_wx(
                dest_lat=43.50,
                dest_lon=7.00,
                depart_utc="2026-12-21T12:00:00Z",
            )

        self.assertEqual(
            unavail_report["marine_discussions"],
            {"departure": None, "arrival": None},
        )
        self.assertEqual(unavail_report["source_status"]["marine_discussions"], "unavailable")

    def test_waypoint_eta_sampling_fault_isolation_and_cli_atomic_write(self):
        # New London (41.35, -72.09) -> Block Island (41.18, -71.56) is ~26.2 NM (> 15 NM)
        times = [
            "2026-12-21T12:00",
            "2026-12-21T14:00",
            "2026-12-21T15:00",
            "2026-12-21T17:00",
        ]
        wx_payload = {
            "hourly": {
                "time": times,
                "wind_speed_10m": [10.0, 14.0, 18.0, 22.0],
                "wind_gusts_10m": [13.0, 18.0, 24.0, 28.0],
                "wind_direction_10m": [200, 95, 90, 85],
                "visibility": [18520, 14816, 9260, 7408],
            }
        }
        marine_payload = {
            "hourly": {
                "time": times,
                "wave_height": [0.5, 1.0, 1.5, 2.0],
                "wave_period": [5.0, 6.0, 7.0, 8.0],
                "wave_direction": [180, 175, 170, 165],
            }
        }
        currents_sample = {
            "station_id": "ACT101",
            "station_name": "The Race",
            "distance_nm": 12.1,
            "units": "kn",
            "events": [
                {
                    "time_utc": "2026-12-21T17:00:00Z",
                    "event_type": "EBB",
                    "speed_kt": 2.1,
                    "mean_flood_dir_deg": 295.0,
                    "mean_ebb_dir_deg": 88.0,
                }
            ],
        }
        afd_sample = {
            "wfo": "OKX",
            "office_name": "NWS New York, NY",
            "issued_utc": "2026-12-21T11:30:00Z",
            "marine_text": "SCA tonight.",
        }

        def fake_fetch_json(url, headers=None, timeout_sec=15.0):
            if "marine-api.open-meteo.com" in url:
                return marine_payload
            return wx_payload

        def fake_obs(station_id, timeout_sec=15.0):
            if station_id == "BAD99":
                raise urllib.error.URLError("timeout")
            if station_id == "44097":
                return parse_station_observation_txt(SAMPLE_BUOY_TXT, "44097")
            return parse_station_observation_txt(SAMPLE_FIXED_TXT, station_id)

        with (
            patch("converters.planner_wx.cli._fetch_json", side_effect=fake_fetch_json),
            patch(
                "converters.planner_wx.cli.fetch_currents",
                return_value=(currents_sample, "ok"),
            ),
            patch(
                "converters.planner_wx.cli.fetch_marine_discussion",
                return_value=(afd_sample, "ok"),
            ),
            patch(
                "converters.planner_wx.cli.fetch_station_observation",
                side_effect=fake_obs,
            ),
        ):
            report = build_route_wx(
                origin_lat=41.35,
                origin_lon=-72.09,
                dest_lat=41.18,
                dest_lon=-71.56,
                speed_kt=5.5,
                depart_utc="2026-12-21T12:00:00Z",
                stations=["44097", "BAD99", "LDLC3"],
            )

        self.assertEqual([w["name"] for w in report["waypoints"]], ["Leg Midpoint", "Arrival"])
        # ~13.1 NM / 5.5 kt = ~2.38h -> 14:23 UTC -> closest slot 14:00 UTC
        self.assertEqual(report["waypoints"][0]["forecast"]["forecast_time_utc"], "2026-12-21T14:00:00Z")
        self.assertEqual(report["waypoints"][0]["forecast"]["wind_kt"], 14.0)
        # ~26.2 NM / 5.5 kt = ~4.76h -> 16:46 UTC -> closest slot 17:00 UTC
        self.assertEqual(report["waypoints"][1]["forecast"]["forecast_time_utc"], "2026-12-21T17:00:00Z")
        self.assertEqual(report["waypoints"][1]["forecast"]["wind_kt"], 22.0)
        self.assertEqual(report["waypoints"][1]["forecast"]["wave_height_ft"], 6.6)
        self.assertEqual(report["marine_discussions"]["departure"], afd_sample)
        self.assertEqual(report["marine_discussions"]["arrival"], afd_sample)
        self.assertEqual(len(report["hazards"]), 1)
        self.assertEqual(report["hazards"][0]["code"], "WIND_AGAINST_CURRENT")
        self.assertEqual([o["station_id"] for o in report["observations"]], ["44097", "LDLC3"])
        self.assertEqual(report["source_status"]["observations"], "partial")
        self.assertIn("station:BAD99", report["source_errors"])

        with tempfile.TemporaryDirectory() as tmp:
            argv = [
                "cli.py",
                "--dest-lat",
                "41.18",
                "--dest-lon",
                "-71.56",
                "--depart-utc",
                "2026-12-21T12:00:00Z",
                "--stations",
                "44097",
                "--output-root",
                tmp,
            ]
            with (
                patch.object(sys, "argv", argv),
                patch("converters.planner_wx.cli._fetch_json", side_effect=fake_fetch_json),
                patch(
                    "converters.planner_wx.cli.fetch_currents",
                    return_value=(None, "unavailable"),
                ),
                patch(
                    "converters.planner_wx.cli.fetch_marine_discussion",
                    return_value=(afd_sample, "ok"),
                ),
                patch(
                    "converters.planner_wx.cli.fetch_station_observation",
                    side_effect=fake_obs,
                ),
                patch("sys.stdout", io.StringIO()),
            ):
                cli_main()

            out_file = os.path.join(tmp, "planner", "route_wx.json")
            self.assertTrue(os.path.isfile(out_file))
            with open(out_file, "r", encoding="utf-8") as f:
                saved = json.load(f)
            self.assertEqual(len(saved["waypoints"]), 1)
            self.assertEqual(saved["waypoints"][0]["name"], "Arrival")
            self.assertEqual(saved["observations"][0]["station_id"], "44097")
            self.assertEqual(saved["marine_discussions"]["departure"]["wfo"], "OKX")


if __name__ == "__main__":
    unittest.main()