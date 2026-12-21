import io
import json
import os
import tempfile
import unittest
import urllib.error
import urllib.parse
from unittest.mock import patch

from converters.brief.cli import build_morning_brief, write_morning_brief_atomic
from converters.brief.currents import (
    fetch_currents,
    fetch_tides,
    find_nearest_station,
    haversine_nm,
)
from converters.brief.weather import (
    classify_convective_risk,
    fetch_coastal_forecast,
    fetch_marine,
    fetch_nws_alerts,
    fetch_weather,
)


def _json_response(data: dict) -> io.BytesIO:
    return io.BytesIO(json.dumps(data).encode("utf-8"))


class BriefFetcherTests(unittest.TestCase):
    def test_weather_parses_12h_summary_visibility_and_cape_risk(self):
        self.assertEqual(classify_convective_risk(320), "LOW")
        self.assertEqual(classify_convective_risk(500), "MODERATE")
        self.assertEqual(classify_convective_risk(1499), "MODERATE")
        self.assertEqual(classify_convective_risk(1500), "HIGH")
        self.assertEqual(classify_convective_risk(None), "UNKNOWN")

        times = [f"2026-05-10T{h:02d}:00" for h in range(16)]
        forecast_payload = {
            "hourly": {
                "time": times,
                "wind_speed_10m": [10.0, 12.0, 18.5] + [11.0] * 13,
                "wind_gusts_10m": [14.0, 16.0, 26.4] + [15.0] * 13,
                "wind_direction_10m": [210] * 16,
                "cape": [120, 450, 980, 1620] + [200] * 10 + [2500, 2600],
                "visibility": [18520, 9260, 3704] + [18520] * 13,
                "pressure_msl": [1016.2] * 16,
            }
        }

        with patch(
            "converters.brief.weather.urllib.request.urlopen",
            return_value=_json_response(forecast_payload),
        ):
            out = fetch_weather(41.32, -71.90)

        self.assertEqual(out["current"]["time_utc"], "2026-05-10T00:00Z")
        self.assertEqual(out["current"]["wind_kt"], 10.0)
        self.assertEqual(out["current"]["gust_kt"], 14.0)
        self.assertEqual(out["current"]["wind_dir_deg"], 210)
        self.assertEqual(out["current"]["cape_jkg"], 120)
        self.assertAlmostEqual(out["current"]["visibility_nm"], 10.0)
        self.assertEqual(out["current"]["pressure_hpa"], 1016.2)

        # Indices 14-15 (2500, 2600 CAPE) are outside the first 12h slice
        self.assertEqual(out["summary_12h"]["max_wind_kt_12h"], 18.5)
        self.assertEqual(out["summary_12h"]["max_gust_kt_12h"], 26.4)
        self.assertEqual(out["summary_12h"]["max_cape_jkg_12h"], 1620)
        self.assertAlmostEqual(out["summary_12h"]["min_visibility_nm_12h"], 2.0)
        self.assertEqual(out["summary_12h"]["convective_risk"], "HIGH")
        self.assertEqual(len(out["hourly_12h"]), 12)

    def test_marine_converts_meters_to_feet(self):
        marine_payload = {
            "hourly": {
                "time": [f"2026-05-10T{h:02d}:00" for h in range(14)],
                "wave_height": [1.0, 1.5, 2.0] + [1.2] * 10 + [4.0],
                "wave_period": [7.5] * 14,
                "wave_direction": [185] * 14,
                "wind_wave_height": [0.6] * 14,
            }
        }

        with patch(
            "converters.brief.weather.urllib.request.urlopen",
            return_value=_json_response(marine_payload),
        ):
            out = fetch_marine(41.32, -71.90)

        self.assertAlmostEqual(out["current"]["wave_height_ft"], 3.3)
        self.assertEqual(out["current"]["wave_period_sec"], 7.5)
        self.assertEqual(out["current"]["wave_dir_deg"], 185)
        self.assertAlmostEqual(out["current"]["wind_wave_height_ft"], 2.0)
        self.assertAlmostEqual(out["summary_12h"]["max_wave_height_ft_12h"], 6.6)

    def test_nws_alerts_sends_required_headers_and_extracts_fields(self):
        alerts_payload = {
            "type": "FeatureCollection",
            "features": [
                {
                    "properties": {
                        "event": "Small Craft Advisory",
                        "severity": "Minor",
                        "headline": "Small Craft Advisory issued for Long Island Sound",
                        "onset": "2026-05-10T10:00:00-04:00",
                        "expires": "2026-05-10T22:00:00-04:00",
                        "instruction": "Inexperienced mariners should avoid navigating in hazardous conditions.",
                    }
                }
            ],
        }

        seen_headers = {}

        def fake_urlopen(req, timeout=15.0):
            seen_headers.update({k.lower(): v for k, v in req.header_items()})
            return _json_response(alerts_payload)

        with patch("converters.brief.weather.urllib.request.urlopen", side_effect=fake_urlopen):
            alerts = fetch_nws_alerts(41.32, -71.90)

        self.assertEqual(seen_headers.get("user-agent"), "tangent-marine-brief/1.0")
        self.assertEqual(seen_headers.get("accept"), "application/geo+json")
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["event"], "Small Craft Advisory")
        self.assertEqual(alerts[0]["severity"], "Minor")

    def test_coastal_forecast_resolves_marine_zone_and_caps_periods(self):
        zones_payload = {
            "type": "FeatureCollection",
            "features": [
                {
                    "properties": {
                        "id": "CTZ012",
                        "type": "public",
                        "name": "Southern New London",
                    }
                },
                {
                    "properties": {
                        "id": "ANZ332",
                        "type": "coastal",
                        "name": "Long Island Sound East of New Haven CT/Port Jefferson NY",
                    }
                },
            ],
        }
        forecast_payload = {
            "properties": {
                "updated": "2026-12-21T14:30:00+00:00",
                "periods": [
                    {
                        "name": f"Period {i}",
                        "detailedForecast": f"W winds 15 to 20 kt. Seas 2 to 4 ft. ({i})",
                    }
                    for i in range(1, 9)
                ],
            }
        }

        seen_urls: list[str] = []
        seen_headers: dict[str, str] = {}

        def fake_urlopen(req, timeout=15.0):
            seen_urls.append(req.full_url)
            seen_headers.update({k.lower(): v for k, v in req.header_items()})
            if "/zones/forecast/ANZ332/forecast" in req.full_url:
                return _json_response(forecast_payload)
            return _json_response(zones_payload)

        with patch("converters.brief.weather.urllib.request.urlopen", side_effect=fake_urlopen):
            cwf, status = fetch_coastal_forecast(41.25, -72.50)

        self.assertEqual(status, "ok")
        self.assertIsNotNone(cwf)
        assert cwf is not None
        self.assertEqual(seen_headers.get("user-agent"), "tangent-marine-brief/1.0")
        self.assertEqual(seen_headers.get("accept"), "application/geo+json")
        self.assertEqual(len(seen_urls), 2)
        self.assertEqual(cwf["zone_id"], "ANZ332")
        self.assertEqual(
            cwf["zone_name"],
            "Long Island Sound East of New Haven CT/Port Jefferson NY",
        )
        self.assertEqual(cwf["updated_utc"], "2026-12-21T14:30:00+00:00")
        self.assertEqual(len(cwf["periods"]), 6)
        self.assertEqual(cwf["periods"][0]["name"], "Period 1")
        self.assertIn("W winds 15 to 20 kt", cwf["periods"][0]["detailed_forecast"])

    def test_coastal_forecast_harbor_fallback_and_unavailable(self):
        land_only_payload = {
            "type": "FeatureCollection",
            "features": [
                {
                    "properties": {
                        "id": "CTZ012",
                        "type": "public",
                        "name": "Southern New London",
                    }
                }
            ],
        }
        adjacent_water_payload = {
            "type": "FeatureCollection",
            "features": [
                {
                    "properties": {
                        "id": "ANZ332",
                        "type": "coastal",
                        "name": "Long Island Sound East of New Haven CT/Port Jefferson NY",
                    }
                }
            ],
        }
        forecast_payload = {
            "properties": {
                "updated": "2026-12-21T14:30:00+00:00",
                "periods": [
                    {
                        "name": "Today",
                        "detailedForecast": "SW winds 10 to 15 kt. Seas 1 to 2 ft.",
                    }
                ],
            }
        }

        probed_points: list[str] = []

        def fake_harbor_urlopen(req, timeout=15.0):
            if "/zones/forecast/ANZ332/forecast" in req.full_url:
                return _json_response(forecast_payload)
            parsed = urllib.parse.urlparse(req.full_url)
            point_val = urllib.parse.parse_qs(parsed.query)["point"][0]
            probed_points.append(point_val)
            # Only the southern cardinal probe (lat - 0.025) hits open water
            if point_val == "41.3250,-71.9000":
                return _json_response(adjacent_water_payload)
            return _json_response(land_only_payload)

        with patch(
            "converters.brief.weather.urllib.request.urlopen",
            side_effect=fake_harbor_urlopen,
        ):
            cwf, status = fetch_coastal_forecast(41.3500, -71.9000)

        self.assertEqual(status, "ok")
        assert cwf is not None
        self.assertEqual(cwf["zone_id"], "ANZ332")
        self.assertEqual(
            probed_points,
            [
                "41.3500,-71.9000",
                "41.3750,-71.9000",
                "41.3250,-71.9000",
            ],
        )

        # Non-US / inland point returns (None, "unavailable")
        def fake_non_us_urlopen(req, timeout=15.0):
            raise urllib.error.HTTPError(
                req.full_url, 404, "Not Found", hdrs=None, fp=None
            )

        with patch(
            "converters.brief.weather.urllib.request.urlopen",
            side_effect=fake_non_us_urlopen,
        ):
            cwf_none, status_unavail = fetch_coastal_forecast(43.50, 7.00)

        self.assertIsNone(cwf_none)
        self.assertEqual(status_unavail, "unavailable")

    def test_currents_lookup_within_25nm_and_offshore_unavailable(self):
        stations_payload = {
            "stations": [
                {"id": "FAR001", "name": "Far Station", "lat": 40.0, "lng": -70.0},
                {"id": "ACT101", "name": "The Race", "lat": 41.22, "lng": -72.04},
            ]
        }
        cp_payload = {
            "current_predictions": {
                "units": "knots",
                "cp": [
                    {
                        "Time": "2026-05-10 01:15",
                        "Type": "slack",
                        "Velocity_Major": "0.0",
                        "meanFloodDir": "305",
                        "meanEbbDir": "125",
                    },
                    {
                        "Time": "2026-05-10 04:42",
                        "Type": "flood",
                        "Velocity_Major": "2.7",
                        "meanFloodDir": "305",
                        "meanEbbDir": "125",
                    },
                    {
                        "Time": "2026-05-10 10:55",
                        "Type": "ebb",
                        "Velocity_Major": "-3.1",
                        "meanFloodDir": "305",
                        "meanEbbDir": "125",
                    },
                ],
            }
        }

        self.assertLess(haversine_nm(41.32, -71.90, 41.22, -72.04), 25.0)
        self.assertIsNone(find_nearest_station(stations_payload, 35.0, -65.0))

        def fake_urlopen(req, timeout=15.0):
            if "stations.json" in req.full_url:
                return _json_response(stations_payload)
            return _json_response(cp_payload)

        with patch("converters.brief.currents.urllib.request.urlopen", side_effect=fake_urlopen):
            currents, status = fetch_currents(41.32, -71.90)
            self.assertEqual(status, "ok")
            self.assertIsNotNone(currents)
            self.assertEqual(currents["station_id"], "ACT101")
            self.assertEqual(len(currents["events"]), 3)
            self.assertEqual(currents["events"][0]["event_type"], "SLACK")
            self.assertEqual(currents["events"][1]["event_type"], "FLOOD")
            self.assertEqual(currents["events"][1]["speed_kt"], 2.7)
            self.assertEqual(currents["events"][2]["event_type"], "EBB")
            self.assertEqual(currents["events"][2]["speed_kt"], 3.1)
            self.assertEqual(currents["events"][2]["time_utc"], "2026-05-10T10:55:00Z")

            offshore_currents, offshore_status = fetch_currents(35.0, -65.0)
            self.assertIsNone(offshore_currents)
            self.assertEqual(offshore_status, "unavailable")

    def test_tides_lookup_within_25nm_and_offshore_unavailable(self):
        stations_payload = {
            "stations": [
                {"id": "8443970", "name": "Boston", "lat": 42.3539, "lng": -71.0503},
                {"id": "8461490", "name": "New London", "lat": 41.3614, "lng": -72.09},
            ]
        }
        hilo_payload = {
            "predictions": [
                {"t": "2026-12-21 02:14", "v": "2.643", "type": "H"},
                {"t": "2026-12-21 08:31", "v": "0.118", "type": "L"},
            ]
        }

        seen_urls: list[str] = []

        def fake_urlopen(req, timeout=15.0):
            seen_urls.append(req.full_url)
            if "stations.json" in req.full_url:
                return _json_response(stations_payload)
            return _json_response(hilo_payload)

        with patch("converters.brief.currents.urllib.request.urlopen", side_effect=fake_urlopen):
            tides, status = fetch_tides(41.32, -71.90)
            self.assertEqual(status, "ok")
            self.assertIsNotNone(tides)
            assert tides is not None
            self.assertIn("type=tidepredictions", seen_urls[0])
            parsed_query = urllib.parse.parse_qs(urllib.parse.urlparse(seen_urls[1]).query)
            self.assertEqual(parsed_query["product"], ["predictions"])
            self.assertEqual(parsed_query["station"], ["8461490"])
            self.assertEqual(parsed_query["datum"], ["MLLW"])
            self.assertEqual(parsed_query["interval"], ["hilo"])
            self.assertEqual(parsed_query["units"], ["english"])
            self.assertEqual(parsed_query["time_zone"], ["gmt"])

            self.assertEqual(tides["station_id"], "8461490")
            self.assertEqual(tides["station_name"], "New London")
            self.assertEqual(tides["datum"], "MLLW")
            self.assertEqual(tides["units"], "ft")
            self.assertEqual(
                tides["events"],
                [
                    {
                        "time_utc": "2026-12-21T02:14:00Z",
                        "event_type": "HIGH",
                        "height_ft": 2.64,
                    },
                    {
                        "time_utc": "2026-12-21T08:31:00Z",
                        "event_type": "LOW",
                        "height_ft": 0.12,
                    },
                ],
            )

            offshore_tides, offshore_status = fetch_tides(35.0, -65.0)
            self.assertIsNone(offshore_tides)
            self.assertEqual(offshore_status, "unavailable")

        with patch(
            "converters.brief.currents.urllib.request.urlopen",
            side_effect=[
                _json_response(stations_payload),
                _json_response({"error": {"message": "No Predictions data"}}),
            ],
        ):
            err_tides, err_status = fetch_tides(41.32, -71.90)
            self.assertIsNone(err_tides)
            self.assertEqual(err_status, "unavailable")

    def test_fault_isolation_atomic_write_and_with_lnm(self):
        coastal_sample = {
            "zone_id": "ANZ332",
            "zone_name": "Long Island Sound East of New Haven CT/Port Jefferson NY",
            "updated_utc": "2026-12-21T14:30:00+00:00",
            "periods": [{"name": "Today", "detailed_forecast": "W winds 15 kt."}],
        }
        tides_sample = {
            "station_id": "8461490",
            "station_name": "New London",
            "distance_nm": 8.95,
            "datum": "MLLW",
            "units": "ft",
            "events": [
                {"time_utc": "2026-12-21T02:14:00Z", "event_type": "HIGH", "height_ft": 2.64},
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            with (
                patch(
                    "converters.brief.cli.fetch_weather",
                    return_value={"current": {"wind_kt": 12.0}, "summary_12h": {}, "hourly_12h": []},
                ),
                patch(
                    "converters.brief.cli.fetch_marine",
                    side_effect=urllib.error.URLError("marine timeout"),
                ),
                patch("converters.brief.cli.fetch_nws_alerts", return_value=[]),
                patch(
                    "converters.brief.cli.fetch_coastal_forecast",
                    return_value=(coastal_sample, "ok"),
                ),
                patch("converters.brief.cli.fetch_currents", return_value=(None, "unavailable")),
                patch("converters.brief.cli.fetch_tides", return_value=(tides_sample, "ok")),
                patch(
                    "converters.brief.cli.run_lnm_batch",
                    return_value={"ATON_CHANGES": 4},
                ) as mock_lnm,
            ):
                brief = build_morning_brief(
                    lat=41.32,
                    lon=-71.90,
                    output_root=tmp,
                    with_lnm=True,
                    lnm_input_dir=os.path.join(tmp, "lnm_in"),
                )
                out_path = write_morning_brief_atomic(brief, tmp)

            mock_lnm.assert_called_once_with(
                input_dir=os.path.join(tmp, "lnm_in"),
                output_root=tmp,
                download=True,
            )
            self.assertTrue(os.path.isfile(out_path))
            self.assertEqual(out_path, os.path.join(tmp, "brief", "morning_brief.json"))

            with open(out_path, "r", encoding="utf-8") as f:
                saved = json.load(f)

            self.assertEqual(saved["weather"]["current"]["wind_kt"], 12.0)
            self.assertIsNone(saved["marine"])
            self.assertIsNone(saved["currents"])
            self.assertEqual(saved["tides"]["station_id"], "8461490")
            self.assertEqual(saved["coastal_forecast"]["zone_id"], "ANZ332")
            self.assertEqual(saved["source_status"]["weather"], "ok")
            self.assertEqual(saved["source_status"]["marine"], "error")
            self.assertEqual(saved["source_status"]["coastal_forecast"], "ok")
            self.assertEqual(saved["source_status"]["currents"], "unavailable")
            self.assertEqual(saved["source_status"]["tides"], "ok")
            self.assertEqual(saved["source_status"]["lnm"], "ok")
            self.assertIn("marine", saved["source_errors"])
            self.assertEqual(saved["lnm_sync"], {"status": "ok", "layers": {"ATON_CHANGES": 4}})

            with (
                patch("converters.brief.cli.fetch_weather", return_value=None),
                patch("converters.brief.cli.fetch_marine", return_value=None),
                patch("converters.brief.cli.fetch_nws_alerts", return_value=[]),
                patch(
                    "converters.brief.cli.fetch_coastal_forecast",
                    side_effect=urllib.error.URLError("cwf timeout"),
                ),
                patch("converters.brief.cli.fetch_currents", return_value=(None, "unavailable")),
                patch(
                    "converters.brief.cli.fetch_tides",
                    side_effect=urllib.error.URLError("tides timeout"),
                ),
            ):
                cwf_err_brief = build_morning_brief(lat=41.32, lon=-71.90, output_root=tmp)

            self.assertIsNone(cwf_err_brief["coastal_forecast"])
            self.assertEqual(cwf_err_brief["source_status"]["coastal_forecast"], "error")
            self.assertIn("coastal_forecast", cwf_err_brief["source_errors"])
            self.assertIsNone(cwf_err_brief["tides"])
            self.assertEqual(cwf_err_brief["source_status"]["tides"], "error")
            self.assertIn("tides", cwf_err_brief["source_errors"])


if __name__ == "__main__":
    unittest.main()