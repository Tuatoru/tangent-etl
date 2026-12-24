import argparse
from datetime import datetime, timedelta, timezone
import json
import os
import tempfile
from typing import Any
import urllib.parse

try:
    from ..brief.currents import fetch_currents, fetch_tides, haversine_nm
    from ..brief.weather import (
        FEET_PER_METER,
        METERS_PER_NM,
        OPEN_METEO_FORECAST_URL,
        OPEN_METEO_MARINE_URL,
        _fetch_json,
        fetch_marine_discussion,
    )
except ImportError:
    from converters.brief.currents import fetch_currents, fetch_tides, haversine_nm
    from converters.brief.weather import (
        FEET_PER_METER,
        METERS_PER_NM,
        OPEN_METEO_FORECAST_URL,
        OPEN_METEO_MARINE_URL,
        _fetch_json,
        fetch_marine_discussion,
    )

FORECAST_OFFSETS = (0, 6, 12, 24, 48)
FORECAST_HOURS = 72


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


def fetch_endpoint_forecasts(
    lat: float,
    lon: float,
    depart_dt: datetime,
    offsets: tuple[int, ...] = FORECAST_OFFSETS,
) -> list[dict[str, Any]]:
    """Fetches a 72h Open-Meteo weather + marine forecast and samples fixed hour offsets."""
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
    if not isinstance(wx_hourly, dict) or not isinstance(wx_times, list) or not wx_times:
        raise ValueError("Open-Meteo forecast payload missing hourly data")

    marine_hourly: dict[str, Any] = {}
    marine_times: list[Any] = []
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
            raw_m_times = marine_hourly.get("time")
            if isinstance(raw_m_times, list):
                marine_times = raw_m_times
    except Exception:
        pass

    slots: list[dict[str, Any]] = []
    for offset_hours in offsets:
        target_dt = depart_dt + timedelta(hours=offset_hours)
        wx_idx = _closest_hour_idx(wx_times, target_dt)
        marine_idx = (
            _closest_hour_idx(marine_times, target_dt) if marine_times else None
        )

        wind_kt = _series_val(wx_hourly, "wind_speed_10m", wx_idx)
        gust_kt = _series_val(wx_hourly, "wind_gusts_10m", wx_idx)
        wind_dir = _series_val(wx_hourly, "wind_direction_10m", wx_idx)
        vis_m = _series_val(wx_hourly, "visibility", wx_idx)

        wave_m = _series_val(marine_hourly, "wave_height", marine_idx)
        wave_per = _series_val(marine_hourly, "wave_period", marine_idx)
        wave_dir = _series_val(marine_hourly, "wave_direction", marine_idx)

        slot_time = (
            _format_utc(_parse_iso_utc(str(wx_times[wx_idx])))
            if wx_idx is not None
            else _format_utc(target_dt)
        )

        slots.append(
            {
                "offset_hours": offset_hours,
                "time_utc": slot_time,
                "wind_kt": round(wind_kt, 1) if wind_kt is not None else None,
                "gust_kt": round(gust_kt, 1) if gust_kt is not None else None,
                "wind_dir_deg": int(round(wind_dir)) if wind_dir is not None else None,
                "wave_height_ft": (
                    round(wave_m * FEET_PER_METER, 1) if wave_m is not None else None
                ),
                "wave_period_sec": (
                    round(wave_per, 1) if wave_per is not None else None
                ),
                "wave_dir_deg": (
                    int(round(wave_dir)) if wave_dir is not None else None
                ),
                "visibility_nm": (
                    round(vis_m / METERS_PER_NM, 2) if vis_m is not None else None
                ),
            }
        )
    return slots


def write_route_wx_atomic(payload: dict[str, Any], output_root: str) -> str:
    planner_dir = os.path.join(output_root, "planner")
    os.makedirs(planner_dir, exist_ok=True)
    target_path = os.path.join(planner_dir, "route_wx.json")

    fd, tmp_path = tempfile.mkstemp(
        prefix=".route_wx_", suffix=".tmp", dir=planner_dir
    )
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

    return {"departure": departure_afd, "arrival": arrival_afd}


def build_route_wx(
    dest_lat: float,
    dest_lon: float,
    origin_lat: float | None = None,
    origin_lon: float | None = None,
    depart_utc: str | None = None,
    output_root: str | None = None,
    tide_station: str | None = None,
    current_station: str | None = None,
) -> dict[str, Any]:
    depart_dt = (
        _parse_iso_utc(depart_utc)
        if depart_utc
        else _round_nearest_hour(datetime.now(timezone.utc))
    )
    has_origin = origin_lat is not None and origin_lon is not None
    total_nm = (
        round(haversine_nm(float(origin_lat), float(origin_lon), dest_lat, dest_lon), 2)
        if has_origin
        else 0.0
    )

    source_status: dict[str, str] = {}
    source_errors: dict[str, str] = {}

    departure_forecasts: list[dict[str, Any]] | None = None
    dep_ok = False
    if has_origin:
        try:
            departure_forecasts = fetch_endpoint_forecasts(
                float(origin_lat), float(origin_lon), depart_dt
            )
            dep_ok = True
        except Exception as exc:
            departure_forecasts = None
            source_errors["forecast:departure"] = str(exc)

    arrival_forecasts: list[dict[str, Any]] | None = None
    arr_ok = False
    try:
        arrival_forecasts = fetch_endpoint_forecasts(dest_lat, dest_lon, depart_dt)
        arr_ok = True
    except Exception as exc:
        arrival_forecasts = None
        source_errors["forecast:arrival"] = str(exc)

    if has_origin:
        if dep_ok and arr_ok:
            source_status["forecasts"] = "ok"
        elif dep_ok or arr_ok:
            source_status["forecasts"] = "partial"
        else:
            source_status["forecasts"] = "error"
    else:
        source_status["forecasts"] = "ok" if arr_ok else "error"

    currents: dict[str, Any] | None = None
    try:
        currents_kwargs: dict[str, Any] = {"start_utc": depart_dt, "range_hours": 72}
        if output_root is not None:
            currents_kwargs["output_root"] = output_root
        if current_station:
            currents_kwargs["station_id"] = current_station
        currents, currents_status = fetch_currents(dest_lat, dest_lon, **currents_kwargs)
        source_status["currents"] = currents_status
    except Exception as exc:
        source_status["currents"] = "error"
        source_errors["currents"] = str(exc)

    tides: dict[str, Any] | None = None
    try:
        tides_kwargs: dict[str, Any] = {"start_utc": depart_dt, "range_hours": 72}
        if output_root is not None:
            tides_kwargs["output_root"] = output_root
        if tide_station:
            tides_kwargs["station_id"] = tide_station
        tides, tides_status = fetch_tides(dest_lat, dest_lon, **tides_kwargs)
        source_status["tides"] = tides_status
    except Exception as exc:
        source_status["tides"] = "error"
        source_errors["tides"] = str(exc)

    marine_discussions = _fetch_route_marine_discussions(
        dest_lat=dest_lat,
        dest_lon=dest_lon,
        origin_lat=origin_lat,
        origin_lon=origin_lon,
        source_status=source_status,
        source_errors=source_errors,
    )

    return {
        "generated_at_utc": _format_utc(datetime.now(timezone.utc)),
        "route": {
            "origin": (
                {"lat": origin_lat, "lon": origin_lon} if has_origin else None
            ),
            "destination": {"lat": dest_lat, "lon": dest_lon},
            "depart_utc": _format_utc(depart_dt),
            "total_distance_nm": total_nm,
        },
        "forecasts": {
            "departure": departure_forecasts,
            "arrival": arrival_forecasts,
        },
        "waypoints": [],
        "currents": currents,
        "tides": tides,
        "marine_discussions": marine_discussions,
        "hazards": [],
        "observations": [],
        "source_status": source_status,
        "source_errors": source_errors,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Route-aware Marine Forecasts, Tides, Currents & AFD -> route_wx.json"
    )
    parser.add_argument("--origin-lat", type=float, default=None)
    parser.add_argument("--origin-lon", type=float, default=None)
    parser.add_argument("--dest-lat", type=float, required=True)
    parser.add_argument("--dest-lon", type=float, required=True)
    parser.add_argument("--depart-utc", default=None)
    parser.add_argument("--tide-station", default=None)
    parser.add_argument("--current-station", default=None)
    # Retained as optional no-op flags for compatibility with existing Rust callers.
    parser.add_argument("--speed-kt", type=float, default=None)
    parser.add_argument("--stations", nargs="*", default=[])
    parser.add_argument("--output-root", default="data/output")
    args = parser.parse_args()

    if (args.origin_lat is None) != (args.origin_lon is None):
        parser.error("--origin-lat and --origin-lon must be provided together.")

    payload = build_route_wx(
        dest_lat=args.dest_lat,
        dest_lon=args.dest_lon,
        origin_lat=args.origin_lat,
        origin_lon=args.origin_lon,
        depart_utc=args.depart_utc,
        output_root=args.output_root,
        tide_station=args.tide_station,
        current_station=args.current_station,
    )
    out_path = write_route_wx_atomic(payload, args.output_root)
    print(f"Route weather written: {out_path}")


if __name__ == "__main__":
    main()