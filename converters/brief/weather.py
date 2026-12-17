import json
import urllib.parse
import urllib.request
from typing import Any

OPEN_METEO_FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
OPEN_METEO_MARINE_URL = "https://marine-api.open-meteo.com/v1/marine"
NWS_ALERTS_URL = "https://api.weather.gov/alerts/active"

METERS_PER_NM = 1852.0
FEET_PER_METER = 3.28084
DEFAULT_TIMEOUT_SEC = 15.0
OPEN_METEO_USER_AGENT = "tangent-etl/1.0"
NWS_USER_AGENT = "tangent-marine-brief/1.0"


def _fetch_json(
    url: str,
    headers: dict[str, str] | None = None,
    timeout_sec: float = DEFAULT_TIMEOUT_SEC,
) -> dict[str, Any]:
    req_headers = {"User-Agent": OPEN_METEO_USER_AGENT}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers)
    with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _opt_float(val: Any) -> float | None:
    if val is None:
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _opt_round(val: Any, digits: int = 1) -> float | None:
    num = _opt_float(val)
    return round(num, digits) if num is not None else None


def _normalize_utc_iso(ts: Any) -> str | None:
    if ts is None:
        return None
    s = str(ts).strip()
    if not s:
        return None
    if s.endswith("Z") or "+" in s[10:]:
        return s
    return f"{s}Z"


def _series_at(hourly: dict[str, Any], key: str, idx: int) -> float | None:
    arr = hourly.get(key)
    if not isinstance(arr, list) or idx >= len(arr):
        return None
    return _opt_float(arr[idx])


def _series_slice(hourly: dict[str, Any], key: str, limit: int = 12) -> list[float]:
    arr = hourly.get(key)
    if not isinstance(arr, list):
        return []
    values: list[float] = []
    for raw in arr[:limit]:
        num = _opt_float(raw)
        if num is not None:
            values.append(num)
    return values


def classify_convective_risk(max_cape_jkg: float | None) -> str:
    if max_cape_jkg is None:
        return "UNKNOWN"
    if max_cape_jkg < 500.0:
        return "LOW"
    if max_cape_jkg < 1500.0:
        return "MODERATE"
    return "HIGH"


def parse_weather_payload(payload: dict[str, Any]) -> dict[str, Any]:
    hourly = payload.get("hourly")
    if not isinstance(hourly, dict):
        raise ValueError("Open-Meteo forecast payload missing 'hourly' object")

    times = hourly.get("time")
    if not isinstance(times, list) or not times:
        raise ValueError("Open-Meteo forecast payload missing hourly timestamps")

    vis_m_now = _series_at(hourly, "visibility", 0)
    vis_nm_now = round(vis_m_now / METERS_PER_NM, 2) if vis_m_now is not None else None

    current = {
        "time_utc": _normalize_utc_iso(times[0]),
        "wind_kt": _opt_round(_series_at(hourly, "wind_speed_10m", 0), 1),
        "gust_kt": _opt_round(_series_at(hourly, "wind_gusts_10m", 0), 1),
        "wind_dir_deg": _opt_round(_series_at(hourly, "wind_direction_10m", 0), 0),
        "cape_jkg": _opt_round(_series_at(hourly, "cape", 0), 0),
        "visibility_nm": vis_nm_now,
        "pressure_hpa": _opt_round(_series_at(hourly, "pressure_msl", 0), 1),
    }

    winds_12h = _series_slice(hourly, "wind_speed_10m", 12)
    gusts_12h = _series_slice(hourly, "wind_gusts_10m", 12)
    capes_12h = _series_slice(hourly, "cape", 12)
    vis_m_12h = _series_slice(hourly, "visibility", 12)

    max_cape_12h = round(max(capes_12h), 0) if capes_12h else None
    min_vis_nm_12h = round(min(vis_m_12h) / METERS_PER_NM, 2) if vis_m_12h else None

    summary_12h = {
        "max_wind_kt_12h": round(max(winds_12h), 1) if winds_12h else None,
        "max_gust_kt_12h": round(max(gusts_12h), 1) if gusts_12h else None,
        "max_cape_jkg_12h": max_cape_12h,
        "min_visibility_nm_12h": min_vis_nm_12h,
        "convective_risk": classify_convective_risk(max_cape_12h),
    }

    hourly_12h: list[dict[str, Any]] = []
    for idx in range(min(12, len(times))):
        hourly_12h.append(
            {
                "time_utc": _normalize_utc_iso(times[idx]),
                "wind_kt": _opt_round(_series_at(hourly, "wind_speed_10m", idx), 1),
                "gust_kt": _opt_round(_series_at(hourly, "wind_gusts_10m", idx), 1),
                "wind_dir_deg": _opt_round(_series_at(hourly, "wind_direction_10m", idx), 0),
                "cape_jkg": _opt_round(_series_at(hourly, "cape", idx), 0),
            }
        )

    return {
        "current": current,
        "summary_12h": summary_12h,
        "hourly_12h": hourly_12h,
    }


def fetch_weather(
    lat: float, lon: float, timeout_sec: float = DEFAULT_TIMEOUT_SEC
) -> dict[str, Any]:
    params = urllib.parse.urlencode(
        {
            "latitude": f"{lat:.6f}",
            "longitude": f"{lon:.6f}",
            "wind_speed_unit": "kn",
            "timezone": "UTC",
            "forecast_hours": 24,
            "hourly": "wind_speed_10m,wind_gusts_10m,wind_direction_10m,cape,visibility,pressure_msl",
        }
    )
    payload = _fetch_json(f"{OPEN_METEO_FORECAST_URL}?{params}", timeout_sec=timeout_sec)
    return parse_weather_payload(payload)


def parse_marine_payload(payload: dict[str, Any]) -> dict[str, Any]:
    hourly = payload.get("hourly")
    if not isinstance(hourly, dict):
        raise ValueError("Open-Meteo marine payload missing 'hourly' object")

    times = hourly.get("time")
    if not isinstance(times, list) or not times:
        raise ValueError("Open-Meteo marine payload missing hourly timestamps")

    wave_m_now = _series_at(hourly, "wave_height", 0)
    wind_wave_m_now = _series_at(hourly, "wind_wave_height", 0)
    waves_m_12h = _series_slice(hourly, "wave_height", 12)

    return {
        "current": {
            "time_utc": _normalize_utc_iso(times[0]),
            "wave_height_ft": (
                round(wave_m_now * FEET_PER_METER, 1) if wave_m_now is not None else None
            ),
            "wave_period_sec": _opt_round(_series_at(hourly, "wave_period", 0), 1),
            "wave_dir_deg": _opt_round(_series_at(hourly, "wave_direction", 0), 0),
            "wind_wave_height_ft": (
                round(wind_wave_m_now * FEET_PER_METER, 1)
                if wind_wave_m_now is not None
                else None
            ),
        },
        "summary_12h": {
            "max_wave_height_ft_12h": (
                round(max(waves_m_12h) * FEET_PER_METER, 1) if waves_m_12h else None
            ),
        },
    }


def fetch_marine(
    lat: float, lon: float, timeout_sec: float = DEFAULT_TIMEOUT_SEC
) -> dict[str, Any]:
    params = urllib.parse.urlencode(
        {
            "latitude": f"{lat:.6f}",
            "longitude": f"{lon:.6f}",
            "timezone": "UTC",
            "forecast_hours": 24,
            "hourly": "wave_height,wave_period,wave_direction,wind_wave_height",
        }
    )
    payload = _fetch_json(f"{OPEN_METEO_MARINE_URL}?{params}", timeout_sec=timeout_sec)
    return parse_marine_payload(payload)


def parse_nws_alerts_payload(payload: dict[str, Any]) -> list[dict[str, Any]]:
    features = payload.get("features")
    if not isinstance(features, list):
        return []

    alerts: list[dict[str, Any]] = []
    for feat in features:
        if not isinstance(feat, dict):
            continue
        props = feat.get("properties")
        if not isinstance(props, dict):
            continue
        alerts.append(
            {
                "event": props.get("event"),
                "severity": props.get("severity"),
                "headline": props.get("headline"),
                "onset": props.get("onset"),
                "expires": props.get("expires"),
                "instruction": props.get("instruction"),
            }
        )
    return alerts


def fetch_nws_alerts(
    lat: float, lon: float, timeout_sec: float = DEFAULT_TIMEOUT_SEC
) -> list[dict[str, Any]]:
    params = urllib.parse.urlencode({"point": f"{lat:.4f},{lon:.4f}"})
    payload = _fetch_json(
        f"{NWS_ALERTS_URL}?{params}",
        headers={
            "User-Agent": NWS_USER_AGENT,
            "Accept": "application/geo+json",
        },
        timeout_sec=timeout_sec,
    )
    return parse_nws_alerts_payload(payload)