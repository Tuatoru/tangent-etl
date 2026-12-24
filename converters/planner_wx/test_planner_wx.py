from datetime import datetime, timedelta, timezone
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
import urllib.parse
from unittest.mock import patch

from converters.planner_wx.cli import (
    FORECAST_OFFSETS,
    build_route_wx,
    fetch_endpoint_forecasts,
    main as cli_main,
)


def _hourly_series(hours: int = 60, base_wind: float = 10.0, base_wave_m: float = 0.6):
    times = []
    winds = []
    gusts = []
    dirs = []
    vis = []
    waves = []
    periods = []
    wave_dirs = []
    start = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)
    for h in range(hours):
        dt = start + timedelta(hours=h)
        times.append(dt.strftime("%Y-%m-%dT%H:00"))
        winds.append(round(base_wind + h * 0.25, 1))
        gusts.append(round(base_wind + 4.0 + h * 0.25, 1))
        dirs.append((200 + h) % 360)
        vis.append(18520 if h < 24 else 9260)
        waves.append(round(base_wave_m + h * 0.02, 2))
        periods.append(round(5.0 + (h % 5) * 0.5, 1))
        wave_dirs.append((180 + h) % 360)

    wx_payload = {
        "hourly": {
            "time": times,
            "wind_speed_10m": winds,
            "wind_gusts_10m": gusts,
            "wind_direction_10m": dirs,
            "visibility": vis,
        }
    }
    marine_payload = {
        "hourly": {
            "time": times,
            "wave_height": waves,
            "wave_period": periods,
            "wave_direction": wave_dirs,
        }
    }
    return wx_payload, marine_payload


class PlannerWxTests(unittest.TestCase):
    def test_package_init_exports(self):
        import converters.planner_wx as planner_pkg

        for name in (
            "FORECAST_OFFSETS",
            "build_route_wx",
            "fetch_endpoint_forecasts",
            "write_route_wx_atomic",
        ):
            self.assertTrue(hasattr(planner_pkg, name), f"Missing export: {name}")

    def test_fetch_endpoint_forecasts_samples_fixed_offsets_and_survives_marine_error(self):
        wx_payload, marine_payload = _hourly_series(hours=60, base_wind=12.0, base_wave_m=1.0)
        depart = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)

        def fake_fetch_json(url, headers=None, timeout_sec=15.0):
            return marine_payload if "marine-api.open-meteo.com" in url else wx_payload

        with patch("converters.planner_wx.cli._fetch_json", side_effect=fake_fetch_json):
            slots = fetch_endpoint_forecasts(41.18, -71.56, depart)

        self.assertEqual([s["offset_hours"] for s in slots], list(FORECAST_OFFSETS))
        self.assertEqual(slots[0]["time_utc"], "2026-12-21T12:00:00Z")
        self.assertEqual(slots[0]["wind_kt"], 12.0)
        self.assertEqual(slots[0]["gust_kt"], 16.0)
        self.assertEqual(slots[0]["wind_dir_deg"], 200)
        self.assertAlmostEqual(slots[0]["wave_height_ft"], 3.3, places=1)
        self.assertEqual(slots[0]["visibility_nm"], 10.0)

        # +48h slot
        self.assertEqual(slots[4]["offset_hours"], 48)
        self.assertEqual(slots[4]["time_utc"], "2026-12-23T12:00:00Z")
        self.assertEqual(slots[4]["wind_kt"], 24.0)
        self.assertEqual(slots[4]["visibility_nm"], 5.0)

        # Sheltered harbor where marine API fails still returns atmospheric slots
        def fake_wx_only(url, headers=None, timeout_sec=15.0):
            if "marine-api.open-meteo.com" in url:
                raise urllib.error.HTTPError(url, 400, "Bad Request", hdrs=None, fp=None)
            return wx_payload

        with patch("converters.planner_wx.cli._fetch_json", side_effect=fake_wx_only):
            wx_only_slots = fetch_endpoint_forecasts(41.35, -72.09, depart)

        self.assertEqual(len(wx_only_slots), 5)
        self.assertEqual(wx_only_slots[0]["wind_kt"], 12.0)
        self.assertIsNone(wx_only_slots[0]["wave_height_ft"])
        self.assertIsNone(wx_only_slots[0]["wave_period_sec"])
        self.assertIsNone(wx_only_slots[0]["wave_dir_deg"])

    def test_build_route_wx_omits_departure_without_origin_and_includes_tides_and_currents(self):
        wx_payload, marine_payload = _hourly_series()
        depart_dt = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)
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
        tides_sample = {
            "station_id": "8461490",
            "station_name": "New London",
            "distance_nm": 3.8,
            "datum": "MLLW",
            "units": "ft",
            "events": [
                {"time_utc": "2026-12-21T14:15:00Z", "event_type": "HIGH", "height_ft": 2.7},
                {"time_utc": "2026-12-21T20:30:00Z", "event_type": "LOW", "height_ft": 0.2},
            ],
        }
        box_afd = {
            "wfo": "BOX",
            "office_name": "NWS Boston/Norton, MA",
            "issued_utc": "2026-12-21T11:45:00Z",
            "marine_text": "Rough seas near Block Island.",
        }

        def fake_fetch_json(url, headers=None, timeout_sec=15.0):
            return marine_payload if "marine-api.open-meteo.com" in url else wx_payload

        with (
            patch("converters.planner_wx.cli._fetch_json", side_effect=fake_fetch_json),
            patch(
                "converters.planner_wx.cli.fetch_currents",
                return_value=(currents_sample, "ok"),
            ) as mock_currents,
            patch(
                "converters.planner_wx.cli.fetch_tides",
                return_value=(tides_sample, "ok"),
            ) as mock_tides,
            patch(
                "converters.planner_wx.cli.fetch_marine_discussion",
                return_value=(box_afd, "ok"),
            ) as mock_afd,
        ):
            report = build_route_wx(
                dest_lat=41.18,
                dest_lon=-71.56,
                depart_utc="2026-12-21T12:00:00Z",
            )

        mock_currents.assert_called_once_with(
            41.18, -71.56, start_utc=depart_dt, range_hours=72
        )
        mock_tides.assert_called_once_with(
            41.18, -71.56, start_utc=depart_dt, range_hours=72
        )
        mock_afd.assert_called_once_with(41.18, -71.56)
        self.assertIsNone(report["route"]["origin"])
        self.assertEqual(report["route"]["total_distance_nm"], 0.0)
        self.assertIsNone(report["forecasts"]["departure"])
        self.assertEqual(len(report["forecasts"]["arrival"]), 5)
        self.assertEqual(report["waypoints"], [])
        self.assertEqual(report["observations"], [])
        self.assertEqual(report["hazards"], [])
        self.assertEqual(report["currents"], currents_sample)
        self.assertEqual(report["tides"], tides_sample)
        self.assertEqual(report["currents_by_station"], {"ACT101": currents_sample})
        self.assertEqual(report["tides_by_station"], {"8461490": tides_sample})
        self.assertEqual(report["source_status"]["forecasts"], "ok")
        self.assertEqual(report["source_status"]["currents"], "ok")
        self.assertEqual(report["source_status"]["tides"], "ok")
        self.assertEqual(report["source_status"]["marine_discussions"], "ok")

    def test_build_route_wx_batch_caches_up_to_5_stations_and_isolates_failures(self):
        wx_payload, marine_payload = _hourly_series()
        depart_dt = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)

        seen_current_ids: list[str] = []
        seen_tide_ids: list[str] = []

        def fake_fetch_json(url, headers=None, timeout_sec=15.0):
            return marine_payload if "marine-api.open-meteo.com" in url else wx_payload

        def fake_fetch_currents(
            lat, lon, start_utc=None, range_hours=None, output_root=None, station_id=None
        ):
            seen_current_ids.append(station_id)
            if station_id == "ACT_ERR":
                raise urllib.error.URLError("co-ops current timeout")
            if station_id == "ACT_UNAVAIL":
                return None, "unavailable"
            return (
                {
                    "station_id": station_id,
                    "station_name": f"Current {station_id}",
                    "distance_nm": 2.5,
                    "units": "kn",
                    "events": [
                        {
                            "time_utc": "2026-12-21T15:00:00Z",
                            "event_type": "FLOOD",
                            "speed_kt": 1.8,
                        }
                    ],
                },
                "ok",
            )

        def fake_fetch_tides(
            lat, lon, start_utc=None, range_hours=None, output_root=None, station_id=None
        ):
            seen_tide_ids.append(station_id)
            return (
                {
                    "station_id": station_id,
                    "station_name": f"Tide {station_id}",
                    "distance_nm": 1.2,
                    "datum": "MLLW",
                    "units": "ft",
                    "events": [
                        {
                            "time_utc": "2026-12-21T14:00:00Z",
                            "event_type": "HIGH",
                            "height_ft": 3.1,
                        }
                    ],
                },
                "ok",
            )

        with (
            patch("converters.planner_wx.cli._fetch_json", side_effect=fake_fetch_json),
            patch("converters.planner_wx.cli.fetch_currents", side_effect=fake_fetch_currents),
            patch("converters.planner_wx.cli.fetch_tides", side_effect=fake_fetch_tides),
            patch(
                "converters.planner_wx.cli.fetch_marine_discussion",
                return_value=(None, "unavailable"),
            ),
        ):
            report = build_route_wx(
                dest_lat=41.18,
                dest_lon=-71.56,
                depart_utc="2026-12-21T12:00:00Z",
                output_root="data/output",
                # 6 provided (with duplicate), capped at 5 after deduplication
                current_stations=[
                    "act101",
                    "ACT_ERR",
                    "ACT101",
                    "ACT2561",
                    "ACT_UNAVAIL",
                    "ACT300",
                    "ACT999",
                ],
                tide_stations=["8461490", "8452660", "8461490", "8443970"],
            )

        self.assertEqual(
            seen_current_ids,
            ["ACT101", "ACT_ERR", "ACT2561", "ACT_UNAVAIL", "ACT300"],
        )
        self.assertEqual(seen_tide_ids, ["8461490", "8452660", "8443970"])

        self.assertEqual(
            list(report["currents_by_station"].keys()),
            ["ACT101", "ACT2561", "ACT300"],
        )
        self.assertEqual(report["currents"]["station_id"], "ACT101")
        self.assertEqual(report["source_status"]["currents"], "partial")
        self.assertIn("currents:ACT_ERR", report["source_errors"])

        self.assertEqual(
            list(report["tides_by_station"].keys()),
            ["8461490", "8452660", "8443970"],
        )
        self.assertEqual(report["tides"]["station_id"], "8461490")
        self.assertEqual(report["source_status"]["tides"], "ok")
        self.assertEqual(depart_dt, datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc))

    def test_build_route_wx_queries_coops_with_72h_begin_date_and_range(self):
        wx_payload, marine_payload = _hourly_series()
        currents_stations = {
            "stations": [{"id": "ACT101", "name": "The Race", "lat": 41.22, "lng": -72.04}]
        }
        tide_stations = {
            "stations": [{"id": "8461490", "name": "New London", "lat": 41.36, "lng": -72.09}]
        }
        cp_payload = {
            "current_predictions": {
                "cp": [
                    {
                        "Time": "2026-12-23 16:00",
                        "Type": "flood",
                        "Velocity_Major": "2.4",
                        "meanFloodDir": "300",
                        "meanEbbDir": "120",
                    }
                ]
            }
        }
        hilo_payload = {
            "predictions": [{"t": "2026-12-23 18:15", "v": "2.8", "type": "H"}]
        }

        datagetter_queries: list[dict[str, list[str]]] = []

        def fake_fetch_json(url, headers=None, timeout_sec=15.0):
            return marine_payload if "marine-api.open-meteo.com" in url else wx_payload

        def fake_coops_fetch(url, timeout_sec=15.0):
            if "type=currentpredictions" in url:
                return currents_stations
            if "type=tidepredictions" in url:
                return tide_stations
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
            datagetter_queries.append(qs)
            return cp_payload if qs["product"] == ["currents_predictions"] else hilo_payload

        with (
            patch("converters.planner_wx.cli._fetch_json", side_effect=fake_fetch_json),
            patch("converters.brief.currents._fetch_json", side_effect=fake_coops_fetch),
            patch(
                "converters.planner_wx.cli.fetch_marine_discussion",
                return_value=(None, "unavailable"),
            ),
        ):
            report = build_route_wx(
                dest_lat=41.32,
                dest_lon=-71.90,
                depart_utc="2026-12-21T12:00:00Z",
            )

        self.assertEqual(len(datagetter_queries), 2)
        for qs in datagetter_queries:
            self.assertEqual(qs["begin_date"], ["20261221"])
            self.assertEqual(qs["range"], ["72"])
            self.assertNotIn("date", qs)
        self.assertEqual(
            report["currents"]["events"][0]["time_utc"], "2026-12-23T16:00:00Z"
        )
        self.assertEqual(
            report["tides"]["events"][0]["time_utc"], "2026-12-23T18:15:00Z"
        )
        self.assertIn("ACT101", report["currents_by_station"])
        self.assertIn("8461490", report["tides_by_station"])

    def test_fault_isolation_for_tides_currents_forecasts_and_discussions(self):
        wx_payload, marine_payload = _hourly_series()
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

        def fake_fetch_json(url, headers=None, timeout_sec=15.0):
            if "latitude=41.35" in url:
                raise urllib.error.URLError("open-meteo departure timeout")
            return marine_payload if "marine-api.open-meteo.com" in url else wx_payload

        def fake_afd(lat, lon):
            return (okx_afd, "ok") if abs(lat - 41.35) < 0.01 else (box_afd, "ok")

        with (
            patch("converters.planner_wx.cli._fetch_json", side_effect=fake_fetch_json),
            patch(
                "converters.planner_wx.cli.fetch_currents",
                side_effect=urllib.error.URLError("co-ops currents timeout"),
            ),
            patch(
                "converters.planner_wx.cli.fetch_tides",
                return_value=(None, "unavailable"),
            ),
            patch(
                "converters.planner_wx.cli.fetch_marine_discussion",
                side_effect=fake_afd,
            ),
        ):
            report = build_route_wx(
                origin_lat=41.35,
                origin_lon=-72.09,
                dest_lat=41.18,
                dest_lon=-71.56,
                depart_utc="2026-12-21T12:00:00Z",
            )

        self.assertIsNone(report["forecasts"]["departure"])
        self.assertEqual(len(report["forecasts"]["arrival"]), 5)
        self.assertEqual(report["source_status"]["forecasts"], "partial")
        self.assertIn("forecast:departure", report["source_errors"])

        self.assertIsNone(report["currents"])
        self.assertEqual(report["currents_by_station"], {})
        self.assertEqual(report["source_status"]["currents"], "error")
        self.assertIn("currents", report["source_errors"])

        self.assertIsNone(report["tides"])
        self.assertEqual(report["tides_by_station"], {})
        self.assertEqual(report["source_status"]["tides"], "unavailable")

        self.assertEqual(report["marine_discussions"]["departure"], okx_afd)
        self.assertEqual(report["marine_discussions"]["arrival"], box_afd)
        self.assertEqual(report["source_status"]["marine_discussions"], "ok")

    def test_cli_main_atomic_write_multi_station_flags_and_legacy_compat(self):
        wx_dep, mar_dep = _hourly_series(base_wind=10.0, base_wave_m=0.4)
        wx_arr, mar_arr = _hourly_series(base_wind=16.0, base_wave_m=1.2)

        def fake_fetch_json(url, headers=None, timeout_sec=15.0):
            is_dep = "latitude=41.35" in url
            is_mar = "marine-api.open-meteo.com" in url
            if is_dep:
                return mar_dep if is_mar else wx_dep
            return mar_arr if is_mar else wx_arr

        def fake_tides(
            lat, lon, start_utc=None, range_hours=None, output_root=None, station_id=None
        ):
            return (
                {
                    "station_id": station_id,
                    "station_name": f"Station {station_id}",
                    "distance_nm": 3.8,
                    "datum": "MLLW",
                    "units": "ft",
                    "events": [
                        {
                            "time_utc": "2026-12-21T14:15:00Z",
                            "event_type": "HIGH",
                            "height_ft": 2.7,
                        },
                    ],
                },
                "ok",
            )

        def fake_currents(
            lat, lon, start_utc=None, range_hours=None, output_root=None, station_id=None
        ):
            return (
                {
                    "station_id": station_id,
                    "station_name": f"Current {station_id}",
                    "distance_nm": 4.2,
                    "units": "kn",
                    "events": [
                        {
                            "time_utc": "2026-12-21T16:00:00Z",
                            "event_type": "EBB",
                            "speed_kt": 2.0,
                        }
                    ],
                },
                "ok",
            )

        afd_sample = {
            "wfo": "OKX",
            "office_name": "NWS New York, NY",
            "issued_utc": "2026-12-21T11:30:00Z",
            "marine_text": "SCA tonight.",
        }

        with tempfile.TemporaryDirectory() as tmp:
            argv = [
                "cli.py",
                "--origin-lat",
                "41.35",
                "--origin-lon",
                "-72.09",
                "--dest-lat",
                "41.18",
                "--dest-lon",
                "-71.56",
                "--speed-kt",
                "5.5",
                "--stations",
                "44097",
                "--current-stations",
                "ACT101",
                "ACT2561",
                "--tide-stations",
                "8461490",
                "8452660",
                "--depart-utc",
                "2026-12-21T12:00:00Z",
                "--output-root",
                tmp,
            ]
            with (
                patch.object(sys, "argv", argv),
                patch("converters.planner_wx.cli._fetch_json", side_effect=fake_fetch_json),
                patch("converters.planner_wx.cli.fetch_currents", side_effect=fake_currents),
                patch("converters.planner_wx.cli.fetch_tides", side_effect=fake_tides),
                patch(
                    "converters.planner_wx.cli.fetch_marine_discussion",
                    return_value=(afd_sample, "ok"),
                ),
                patch("sys.stdout", io.StringIO()),
            ):
                cli_main()

            out_file = os.path.join(tmp, "planner", "route_wx.json")
            self.assertTrue(os.path.isfile(out_file))
            with open(out_file, "r", encoding="utf-8") as f:
                saved = json.load(f)

            self.assertEqual(len(saved["forecasts"]["departure"]), 5)
            self.assertEqual(len(saved["forecasts"]["arrival"]), 5)
            self.assertEqual(saved["forecasts"]["departure"][0]["wind_kt"], 10.0)
            self.assertEqual(saved["forecasts"]["arrival"][0]["wind_kt"], 16.0)
            self.assertEqual(saved["tides"]["station_id"], "8461490")
            self.assertEqual(saved["currents"]["station_id"], "ACT101")
            self.assertEqual(
                list(saved["currents_by_station"].keys()), ["ACT101", "ACT2561"]
            )
            self.assertEqual(
                list(saved["tides_by_station"].keys()), ["8461490", "8452660"]
            )
            self.assertEqual(saved["waypoints"], [])
            self.assertEqual(saved["observations"], [])


if __name__ == "__main__":
    unittest.main()