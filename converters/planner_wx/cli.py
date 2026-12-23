import argparse
from datetime import datetime, timedelta, timezone
import json
import math
import os
import tempfile
from typing import Any
import urllib.parse

try:
    from ..brief.currents import fetch_currents, haversine_nm
    from ..brief.weather import (
        FEET_PER_METER,
        METERS_PER_NM,
        OPEN_METEO_FORECAST_URL,
        OPEN_METEO_MARINE_URL,
        _fetch_json,
        fetch_marine_discussion,
    )
    from .observations import fetch_station_observation
except ImportError:
    from converters.brief.currents import fetch_currents, haversine_nm
    from converters.brief.weather import (
        FEET_PER_METER,
        METERS_PER_NM,
        OPEN_METEO_FORECAST_URL,
        OPEN_METEO_MARINE_URL,
        _fetch_json,
        fetch_marine_discussion,
    )
    from converters.planner_wx.observations import fetch_station_observation

DEFAULT_SPEED_KT = 5.5
MIDPOINT_THRESHOLD_NM = 15.0
WIND_OPPOSE_MIN_WIND_KT = 12.0
WIND_OPPOSE_MIN_CURRENT_KT = 1.0
WIND_OPPOSE_MAX_ANGLE_DEG = 45.0
FORECAST_HOURS = 72


def signed_angle_diff(a_deg: float, b_deg: float) -> float:
    return (a_deg - b_deg + 180.0) % 360.0 - 180.0


def _round_nearest_hour(dt: datetime) -> datetime:
    utc_dt = dt.astimezone(timezone.utc)
    if utc_dt.minute >= 30:
        utc_dt = utc_dt + timedelta(hours=1)
    return utc_dt.replace(minute=0, second=0, microsecond=0)


def _parse_iso_utc(raw: str) -> datetime:
    s = raw.strip()
    if s.endswith("Z"):
        s = f"{s[:-1]}+00:00"
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _format_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _spherical_midpoint(
    lat1: float, lon1: float, lat2: float, lon2: float
) -> tuple[float, float]:
    phi1, lam1 = math.radians(lat1), math.radians(lon1)
    phi2, lam2 = math.radians(lat2), math.radians(lon2)
    d_lam = lam2 - lam1
    bx = math.cos(phi2) * math.cos(d_lam)
    by = math.cos(phi2) * math.sin(d_lam)
    mid_lat = math.atan2(
        math.sin(phi1) + math.sin(phi2),
        math.sqrt((math.cos(phi1) + bx) ** 2 + by ** 2),
    )
    mid_lon = lam1 + math.atan2(by, math.cos(phi1) + bx)
    mid_lon_deg = (math.degrees(mid_lon) + 540.0) % 360.0 - 180.0
    return round(math.degrees(mid_lat), 6), round(mid_lon_deg, 6)


def build_waypoints(
    dest_lat: float,
    dest_lon: float,
    speed_kt: float,
    depart_utc: datetime,
    origin_lat: float | None = None,
    origin_lon: float | None = None,
) -> tuple[list[dict[str, Any]], float]:
    if speed_kt <= 0.0:
        raise ValueError(f"speed_kt must be positive, got {speed_kt}")

    if origin_lat is None or origin_lon is None:
        return [
            {
                "name": "Arrival",
                "lat": dest_lat,
                "lon": dest_lon,
                "distance_nm": 0.0,
                "eta_utc": _format_utc(depart_utc),
            }
        ], 0.0

    total_nm = haversine_nm(origin_lat, origin_lon, dest_lat, dest_lon)
    waypoints: list[dict[str, Any]] = []
    if total_nm > MIDPOINT_THRESHOLD_NM:
        mid_lat, mid_lon = _spherical_midpoint(
            origin_lat, origin_lon, dest_lat, dest_lon
        )
        mid_nm = total_nm / 2.0
        mid_eta = depart_utc + timedelta(hours=mid_nm / speed_kt)
        waypoints.append(
            {
                "name": "Leg Midpoint",
                "lat": mid_lat,
                "lon": mid_lon,
                "distance_nm": round(mid_nm, 2),
                "eta_utc": _format_utc(mid_eta),
            }
        )

    arr_eta = depart_utc + timedelta(hours=total_nm / speed_kt)
    waypoints.append(
        {
            "name": "Arrival",
            "lat": dest_lat,
            "lon": dest_lon,
            "distance_nm": round(total_nm, 2),
            "eta_utc": _format_utc(arr_eta),
        }
    )
    return waypoints, round(total_nm, 2)


def _closest_hour_idx(times: list[Any], target_dt: datetime) -> int | None:
    best_idx: int | None = None
    best_diff = float("inf")
    for idx, raw_ts in enumerate(times):
        if raw_ts is None:
            continue
        try:
            slot_dt = _parse_iso_utc(str(raw_ts))
        except ValueError:
            continue
        diff = abs((slot_dt - target_dt).total_seconds())
        if diff < best_diff:
            best_diff = diff
            best_idx = idx
    return best_idx


def _series_val(hourly: dict[str, Any], key: str, idx: int | None) -> float | None:
    if idx is None:
        return None
    arr = hourly.get(key)
    if not isinstance(arr, list) or idx >= len(arr) or arr[idx] is None:
        return None
    try:
        return float(arr[idx])
    except (TypeError, ValueError):
        return None


def _fetch_waypoint_forecast(lat: float, lon: float, eta_utc: datetime) -> dict[str, Any]:
    wx_params = urllib.parse.urlencode(
        {
            "latitude": f"{lat:.6f}",
            "longitude": f"{lon:.6f}",
            "wind_speed_unit": "kn",
            "timezone": "UTC",
            "forecast_hours": FORECAST_HOURS,
            "hourly": "wind_speed_10m,wind_gusts_10m,wind_direction_10m,visibility",
        }
    )
    wx_payload = _fetch_json(f"{OPEN_METEO_FORECAST_URL}?{wx_params}")
    wx_hourly = wx_payload.get("hourly") if isinstance(wx_payload, dict) else None
    wx_times = wx_hourly.get("time") if isinstance(wx_hourly, dict) else None
    wx_idx = _closest_hour_idx(wx_times, eta_utc) if isinstance(wx_times, list) else None

    marine_hourly: dict[str, Any] = {}
    marine_idx: int | None = None
    try:
        marine_params = urllib.parse.urlencode(
            {
                "latitude": f"{lat:.6f}",
                "longitude": f"{lon:.6f}",
                "timezone": "UTC",
                "forecast_hours": FORECAST_HOURS,
                "hourly": "wave_height,wave_period,wave_direction",
            }
        )
        marine_payload = _fetch_json(f"{OPEN_METEO_MARINE_URL}?{marine_params}")
        if isinstance(marine_payload, dict) and isinstance(
            marine_payload.get("hourly"), dict
        ):
            marine_hourly = marine_payload["hourly"]
            m_times = marine_hourly.get("time")
            if isinstance(m_times, list):
                marine_idx = _closest_hour_idx(m_times, eta_utc)
    except Exception:
        pass

    wind_kt = _series_val(wx_hourly or {}, "wind_speed_10m", wx_idx)
    gust_kt = _series_val(wx_hourly or {}, "wind_gusts_10m", wx_idx)
    wind_dir = _series_val(wx_hourly or {}, "wind_direction_10m", wx_idx)
    vis_m = _series_val(wx_hourly or {}, "visibility", wx_idx)

    wave_m = _series_val(marine_hourly, "wave_height", marine_idx)
    wave_per = _series_val(marine_hourly, "wave_period", marine_idx)
    wave_dir = _series_val(marine_hourly, "wave_direction", marine_idx)

    forecast_time = None
    if isinstance(wx_times, list) and wx_idx is not None:
        forecast_time = _format_utc(_parse_iso_utc(str(wx_times[wx_idx])))

    return {
        "forecast_time_utc": forecast_time,
        "wind_kt": round(wind_kt, 1) if wind_kt is not None else None,
        "gust_kt": round(gust_kt, 1) if gust_kt is not None else None,
        "wind_dir_deg": int(round(wind_dir)) if wind_dir is not None else None,
        "visibility_nm": round(vis_m / METERS_PER_NM, 2) if vis_m is not None else None,
        "wave_height_ft": round(wave_m * FEET_PER_METER, 1) if wave_m is not None else None,
        "wave_period_sec": round(wave_per, 1) if wave_per is not None else None,
        "wave_dir_deg": int(round(wave_dir)) if wave_dir is not None else None,
    }


def check_wind_against_current(
    arrival_forecast: dict[str, Any] | None,
    currents: dict[str, Any] | None,
    arrival_eta_utc: datetime,
) -> dict[str, Any] | None:
    if not arrival_forecast or not currents:
        return None
    wind_kt = arrival_forecast.get("wind_kt")
    wind_dir_deg = arrival_forecast.get("wind_dir_deg")
    if wind_kt is None or wind_dir_deg is None or wind_kt < WIND_OPPOSE_MIN_WIND_KT:
        return None

    events = currents.get("events")
    if not isinstance(events, list):
        return None

    best_event: dict[str, Any] | None = None
    best_diff = float("inf")
    for ev in events:
        if not isinstance(ev, dict):
            continue
        ev_type = str(ev.get("event_type") or "").upper()
        if ev_type not in ("FLOOD", "EBB"):
            continue
        raw_time = ev.get("time_utc")
        if not raw_time:
            continue
        try:
            ev_dt = _parse_iso_utc(str(raw_time))
        except ValueError:
            continue
        diff = abs((ev_dt - arrival_eta_utc).total_seconds())
        if diff < best_diff:
            best_diff = diff
            best_event = ev

    if best_event is None:
        return None

    ev_type = str(best_event["event_type"]).upper()
    current_speed_kt = best_event.get("speed_kt")
    current_set_deg = (
        best_event.get("mean_flood_dir_deg")
        if ev_type == "FLOOD"
        else best_event.get("mean_ebb_dir_deg")
    )
    if (
        current_speed_kt is None
        or current_set_deg is None
        or current_speed_kt < WIND_OPPOSE_MIN_CURRENT_KT
    ):
        return None

    if abs(signed_angle_diff(float(wind_dir_deg), float(current_set_deg))) > WIND_OPPOSE_MAX_ANGLE_DEG:
        return None

    label = "Flood" if ev_type == "FLOOD" else "Ebb"
    return {
        "code": "WIND_AGAINST_CURRENT",
        "severity": "AMBER",
        "message": (
            f"Wind ({int(round(wind_dir_deg)):03d}°T @ {wind_kt:.1f} kt) "
            f"opposes {label} current (set {int(round(current_set_deg)):03d}°T @ "
            f"{current_speed_kt:.1f} kt) near arrival — expect steep chop."
        ),
    }


def write_route_wx_atomic(payload: dict[str, Any], output_root: str) -> str:
    planner_dir = os.path.join(output_root, "planner")
    os.makedirs(planner_dir, exist_ok=True)
    target_path = os.path.join(planner_dir, "route_wx.json")

    fd, tmp_path = tempfile.mkstemp(prefix=".route_wx_", suffix=".tmp", dir=planner_dir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump(payload, out, indent=2)
            out.write("\n")
        os.replace(tmp_path, target_path)
    except Exception:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise
    return target_path


def _fetch_route_marine_discussions(
    dest_lat: float,
    dest_lon: float,
    origin_lat: float | None,
    origin_lon: float | None,
    source_status: dict[str, str],
    source_errors: dict[str, str],
) -> dict[str, dict[str, Any] | None]:
    has_origin = origin_lat is not None and origin_lon is not None
    dep_lat = float(origin_lat) if has_origin else float(dest_lat)
    dep_lon = float(origin_lon) if has_origin else float(dest_lon)
    arr_lat = float(dest_lat)
    arr_lon = float(dest_lon)

    departure_afd: dict[str, Any] | None = None
    dep_status = "unavailable"
    try:
        departure_afd, dep_status = fetch_marine_discussion(dep_lat, dep_lon)
    except Exception as exc:
        departure_afd = None
        dep_status = "error"
        source_errors["marine_discussion:departure"] = str(exc)

    arrival_afd: dict[str, Any] | None = None
    if arr_lat == dep_lat and arr_lon == dep_lon:
        arrival_afd = departure_afd
        arr_status = dep_status
    else:
        arr_status = "unavailable"
        try:
            arrival_afd, arr_status = fetch_marine_discussion(arr_lat, arr_lon)
        except Exception as exc:
            arrival_afd = None
            arr_status = "error"
            source_errors["marine_discussion:arrival"] = str(exc)

    if dep_status == "ok" and arr_status == "ok":
        source_status["marine_discussions"] = "ok"
    elif dep_status == "ok" or arr_status == "ok":
        source_status["marine_discussions"] = "partial"
    elif dep_status == "error" or arr_status == "error":
        source_status["marine_discussions"] = "error"
    else:
        source_status["marine_discussions"] = "unavailable"

    return {
        "departure": departure_afd,
        "arrival": arrival_afd,
    }


def build_route_wx(
    dest_lat: float,
    dest_lon: float,
    origin_lat: float | None = None,
    origin_lon: float | None = None,
    speed_kt: float = DEFAULT_SPEED_KT,
    depart_utc: str | None = None,
    stations: list[str] | None = None,
) -> dict[str, Any]:
    depart_dt = (
        _parse_iso_utc(depart_utc)
        if depart_utc
        else _round_nearest_hour(datetime.now(timezone.utc))
    )
    waypoints, total_nm = build_waypoints(
        dest_lat=dest_lat,
        dest_lon=dest_lon,
        speed_kt=speed_kt,
        depart_utc=depart_dt,
        origin_lat=origin_lat,
        origin_lon=origin_lon,
    )

    source_status: dict[str, str] = {}
    source_errors: dict[str, str] = {}
    wx_ok = True
    for wp in waypoints:
        try:
            wp["forecast"] = _fetch_waypoint_forecast(
                wp["lat"], wp["lon"], _parse_iso_utc(wp["eta_utc"])
            )
        except Exception as exc:
            wp["forecast"] = None
            wx_ok = False
            source_errors[f"waypoint:{wp['name']}"] = str(exc)
    source_status["waypoints"] = "ok" if wx_ok else "partial"

    currents: dict[str, Any] | None = None
    try:
        currents, currents_status = fetch_currents(dest_lat, dest_lon)
        source_status["currents"] = currents_status
    except Exception as exc:
        source_status["currents"] = "error"
        source_errors["currents"] = str(exc)

    marine_discussions = _fetch_route_marine_discussions(
        dest_lat=dest_lat,
        dest_lon=dest_lon,
        origin_lat=origin_lat,
        origin_lon=origin_lon,
        source_status=source_status,
        source_errors=source_errors,
    )

    hazards: list[dict[str, Any]] = []
    arrival_wp = waypoints[-1]
    hazard = check_wind_against_current(
        arrival_wp.get("forecast"), currents, _parse_iso_utc(arrival_wp["eta_utc"])
    )
    if hazard is not None:
        hazards.append(hazard)

    observations: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    obs_errors = 0
    for raw_id in stations or []:
        stn_id = raw_id.strip().upper()
        if not stn_id or stn_id in seen_ids:
            continue
        seen_ids.add(stn_id)
        try:
            obs = fetch_station_observation(stn_id)
            if obs is not None:
                observations.append(obs)
            else:
                obs_errors += 1
                source_errors[f"station:{stn_id}"] = "unavailable"
        except Exception as exc:
            obs_errors += 1
            source_errors[f"station:{stn_id}"] = str(exc)

    if not seen_ids:
        source_status["observations"] = "none"
    elif obs_errors == 0:
        source_status["observations"] = "ok"
    elif observations:
        source_status["observations"] = "partial"
    else:
        source_status["observations"] = "unavailable"

    return {
        "generated_at_utc": _format_utc(datetime.now(timezone.utc)),
        "route": {
            "origin": (
                {"lat": origin_lat, "lon": origin_lon}
                if origin_lat is not None and origin_lon is not None
                else None
            ),
            "destination": {"lat": dest_lat, "lon": dest_lon},
            "speed_kt": speed_kt,
            "depart_utc": _format_utc(depart_dt),
            "total_distance_nm": total_nm,
        },
        "waypoints": waypoints,
        "currents": currents,
        "marine_discussions": marine_discussions,
        "hazards": hazards,
        "observations": observations,
        "source_status": source_status,
        "source_errors": source_errors,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Route-aware Marine Weather, Currents & NDBC Observations -> route_wx.json"
    )
    parser.add_argument("--origin-lat", type=float, default=None)
    parser.add_argument("--origin-lon", type=float, default=None)
    parser.add_argument("--dest-lat", type=float, required=True)
    parser.add_argument("--dest-lon", type=float, required=True)
    parser.add_argument("--speed-kt", type=float, default=DEFAULT_SPEED_KT)
    parser.add_argument("--depart-utc", default=None)
    parser.add_argument("--stations", nargs="*", default=[])
    parser.add_argument("--output-root", default="data/output")
    args = parser.parse_args()

    if (args.origin_lat is None) != (args.origin_lon is None):
        parser.error("--origin-lat and --origin-lon must be provided together.")
    if args.speed_kt <= 0.0:
        parser.error("--speed-kt must be greater than 0.")

    payload = build_route_wx(
        dest_lat=args.dest_lat,
        dest_lon=args.dest_lon,
        origin_lat=args.origin_lat,
        origin_lon=args.origin_lon,
        speed_kt=args.speed_kt,
        depart_utc=args.depart_utc,
        stations=args.stations,
    )
    out_path = write_route_wx_atomic(payload, args.output_root)
    print(f"Route weather written: {out_path}")


if __name__ == "__main__":
    main()