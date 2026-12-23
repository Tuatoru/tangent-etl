from datetime import datetime, timezone
import json
import math
import urllib.parse
import urllib.request
from typing import Any

COOPS_STATIONS_URL = (
    "https://api.tidesandcurrents.noaa.gov/mdapi/prod/webapi/stations.json"
    "?type=currentpredictions"
)
COOPS_TIDE_STATIONS_URL = (
    "https://api.tidesandcurrents.noaa.gov/mdapi/prod/webapi/stations.json"
    "?type=tidepredictions"
)
COOPS_DATAGETTER_URL = "https://api.tidesandcurrents.noaa.gov/api/prod/datagetter"

EARTH_RADIUS_NM = 3440.065
DEFAULT_MAX_DISTANCE_NM = 25.0
DEFAULT_TIMEOUT_SEC = 15.0
USER_AGENT = "tangent-marine-brief/1.0"

_TIDE_TYPE_MAP = {
    "H": "HIGH",
    "HIGH": "HIGH",
    "L": "LOW",
    "LOW": "LOW",
}


def _fetch_json(url: str, timeout_sec: float = DEFAULT_TIMEOUT_SEC) -> dict[str, Any]:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
        return json.loads(resp.read().decode("utf-8"))


def haversine_nm(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lon2 - lon1)

    a = (
        math.sin(d_phi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * (math.sin(d_lambda / 2.0) ** 2)
    )
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))
    return EARTH_RADIUS_NM * c


def _opt_float(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _normalize_coops_time_utc(raw_time: Any) -> str | None:
    if raw_time is None:
        return None
    s = str(raw_time).strip()
    if not s:
        return None
    if "T" in s:
        return s if (s.endswith("Z") or "+" in s[10:]) else f"{s}Z"
    if " " in s:
        date_part, time_part = s.split(" ", 1)
        if len(time_part) == 5:
            time_part = f"{time_part}:00"
        return f"{date_part}T{time_part}Z"
    return s


def _coops_date_params(
    start_utc: datetime | None, range_hours: int | None
) -> dict[str, str]:
    if start_utc is not None and range_hours is not None:
        utc_dt = (
            start_utc.replace(tzinfo=timezone.utc)
            if start_utc.tzinfo is None
            else start_utc.astimezone(timezone.utc)
        )
        return {
            "begin_date": utc_dt.strftime("%Y%m%d"),
            "range": str(range_hours),
        }
    return {"date": "today"}


def find_nearest_station(
    stations_payload: dict[str, Any],
    lat: float,
    lon: float,
    max_distance_nm: float = DEFAULT_MAX_DISTANCE_NM,
) -> dict[str, Any] | None:
    stations = stations_payload.get("stations")
    if not isinstance(stations, list):
        return None

    best: dict[str, Any] | None = None
    best_dist = float("inf")

    for stn in stations:
        if not isinstance(stn, dict):
            continue
        stn_id = stn.get("id")
        stn_lat = _opt_float(stn.get("lat"))
        stn_lon = _opt_float(stn.get("lng") if stn.get("lng") is not None else stn.get("lon"))
        if not stn_id or stn_lat is None or stn_lon is None:
            continue

        dist_nm = haversine_nm(lat, lon, stn_lat, stn_lon)
        if dist_nm <= max_distance_nm and dist_nm < best_dist:
            best_dist = dist_nm
            best = {
                "station_id": str(stn_id),
                "station_name": str(stn.get("name") or stn_id),
                "lat": stn_lat,
                "lon": stn_lon,
                "distance_nm": round(dist_nm, 2),
            }

    return best


def parse_currents_predictions(
    payload: dict[str, Any], station_meta: dict[str, Any]
) -> dict[str, Any] | None:
    if "error" in payload:
        return None

    cp_block = payload.get("current_predictions")
    if not isinstance(cp_block, dict):
        return None

    rows = cp_block.get("cp")
    if not isinstance(rows, list) or not rows:
        return None

    events: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        raw_type = str(row.get("Type") or row.get("type") or "").strip().upper()
        if raw_type not in {"FLOOD", "EBB", "SLACK"}:
            continue

        vel = _opt_float(
            row.get("Velocity_Major")
            if row.get("Velocity_Major") is not None
            else row.get("Speed")
        )
        speed_kt = round(abs(vel), 2) if vel is not None else (0.0 if raw_type == "SLACK" else None)

        flood_dir = _opt_float(
            row.get("meanFloodDir")
            if row.get("meanFloodDir") is not None
            else row.get("Mean_Flood_Dir")
        )
        ebb_dir = _opt_float(
            row.get("meanEbbDir")
            if row.get("meanEbbDir") is not None
            else row.get("Mean_Ebb_Dir")
        )

        events.append(
            {
                "time_utc": _normalize_coops_time_utc(row.get("Time") or row.get("t")),
                "event_type": raw_type,
                "speed_kt": speed_kt,
                "mean_flood_dir_deg": round(flood_dir, 1) if flood_dir is not None else None,
                "mean_ebb_dir_deg": round(ebb_dir, 1) if ebb_dir is not None else None,
            }
        )

    if not events:
        return None

    return {
        "station_id": station_meta["station_id"],
        "station_name": station_meta["station_name"],
        "distance_nm": station_meta["distance_nm"],
        "units": "kn",
        "events": events,
    }


def fetch_currents(
    lat: float,
    lon: float,
    max_distance_nm: float = DEFAULT_MAX_DISTANCE_NM,
    timeout_sec: float = DEFAULT_TIMEOUT_SEC,
    start_utc: datetime | None = None,
    range_hours: int | None = None,
) -> tuple[dict[str, Any] | None, str]:
    """Fetches NOAA CO-OPS MAX_SLACK current predictions within max_distance_nm."""
    stations_payload = _fetch_json(COOPS_STATIONS_URL, timeout_sec=timeout_sec)
    station = find_nearest_station(
        stations_payload, lat, lon, max_distance_nm=max_distance_nm
    )
    if station is None:
        return None, "unavailable"

    query = {
        "product": "currents_predictions",
        "station": station["station_id"],
        **_coops_date_params(start_utc, range_hours),
        "time_zone": "gmt",
        "units": "english",
        "interval": "MAX_SLACK",
        "format": "json",
    }
    params = urllib.parse.urlencode(query)
    predictions_payload = _fetch_json(
        f"{COOPS_DATAGETTER_URL}?{params}", timeout_sec=timeout_sec
    )
    parsed = parse_currents_predictions(predictions_payload, station)
    if parsed is None:
        return None, "unavailable"
    return parsed, "ok"


def parse_tide_predictions(
    payload: dict[str, Any], station_meta: dict[str, Any]
) -> dict[str, Any] | None:
    if "error" in payload:
        return None

    rows = payload.get("predictions")
    if not isinstance(rows, list) or not rows:
        return None

    events: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        raw_type = str(row.get("type") or row.get("Type") or "").strip().upper()
        event_type = _TIDE_TYPE_MAP.get(raw_type)
        if event_type is None:
            continue

        raw_height = _opt_float(
            row.get("v") if row.get("v") is not None else row.get("Value")
        )
        height_ft = round(raw_height, 2) if raw_height is not None else None

        events.append(
            {
                "time_utc": _normalize_coops_time_utc(row.get("t") or row.get("Time")),
                "event_type": event_type,
                "height_ft": height_ft,
            }
        )

    if not events:
        return None

    return {
        "station_id": station_meta["station_id"],
        "station_name": station_meta["station_name"],
        "distance_nm": station_meta["distance_nm"],
        "datum": "MLLW",
        "units": "ft",
        "events": events,
    }


def fetch_tides(
    lat: float,
    lon: float,
    max_distance_nm: float = DEFAULT_MAX_DISTANCE_NM,
    timeout_sec: float = DEFAULT_TIMEOUT_SEC,
    start_utc: datetime | None = None,
    range_hours: int | None = None,
) -> tuple[dict[str, Any] | None, str]:
    """Fetches NOAA CO-OPS High/Low tide predictions (MLLW) within max_distance_nm."""
    stations_payload = _fetch_json(COOPS_TIDE_STATIONS_URL, timeout_sec=timeout_sec)
    station = find_nearest_station(
        stations_payload, lat, lon, max_distance_nm=max_distance_nm
    )
    if station is None:
        return None, "unavailable"

    query = {
        "product": "predictions",
        "station": station["station_id"],
        **_coops_date_params(start_utc, range_hours),
        "datum": "MLLW",
        "time_zone": "gmt",
        "units": "english",
        "interval": "hilo",
        "format": "json",
    }
    params = urllib.parse.urlencode(query)
    predictions_payload = _fetch_json(
        f"{COOPS_DATAGETTER_URL}?{params}", timeout_sec=timeout_sec
    )
    parsed = parse_tide_predictions(predictions_payload, station)
    if parsed is None:
        return None, "unavailable"
    return parsed, "ok"