import json
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

OPEN_METEO_FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
OPEN_METEO_MARINE_URL = "https://marine-api.open-meteo.com/v1/marine"
NWS_ALERTS_URL = "https://api.weather.gov/alerts/active"
NWS_ZONES_URL = "https://api.weather.gov/zones"
NWS_ZONE_FORECAST_BASE_URL = "https://api.weather.gov/zones/forecast"
NWS_POINTS_URL = "https://api.weather.gov/points"
NWS_AFD_LOCATIONS_URL = "https://api.weather.gov/products/types/AFD/locations"

NWS_MARINE_ZONE_PREFIXES = (
    "ANZ",
    "AMZ",
    "GMZ",
    "PZZ",
    "PKZ",
    "PHZ",
    "PMZ",
    "LCZ",
    "LEZ",
    "LHZ",
    "LMZ",
    "LOZ",
    "LSZ",
    "SLZ",
)
HARBOR_PROBE_OFFSET_DEG = 0.025
MAX_COASTAL_PERIODS = 6

METERS_PER_NM = 1852.0
FEET_PER_METER = 3.28084
DEFAULT_TIMEOUT_SEC = 15.0
OPEN_METEO_USER_AGENT = "tangent-etl/1.0"
NWS_USER_AGENT = "tangent-marine-brief/1.0"

_AFD_HEADER_SCAN_LINES = 15
_AFD_OFFICE_LINE_RE = re.compile(r"^National\s+Weather\s+Service\s+(.+)$", re.IGNORECASE)
_AFD_STATE_SUFFIX_RE = re.compile(r"^(.+?)\s+([A-Za-z]{2})$")
_AFD_MARINE_HEADER_RE = re.compile(r"(?im)^[ \t]*\.MARINE\.\.\.")
_AFD_NEXT_SECTION_RE = re.compile(
    r"(?m)^[ \t]*(?:&&|\$\$|\.[A-Z]{2,}[A-Z0-9 /&_-]*(?:\.\.\.|[ \t]*$))"
)
_PARA_BREAK_RE = re.compile(r"\r?\n[ \t]*\r?\n+")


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


def _fetch_nws_json(
    url: str,
    timeout_sec: float = DEFAULT_TIMEOUT_SEC,
    accept: str = "application/geo+json",
) -> dict[str, Any]:
    return _fetch_json(
        url,
        headers={
            "User-Agent": NWS_USER_AGENT,
            "Accept": accept,
        },
        timeout_sec=timeout_sec,
    )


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


def _harbor_probe_points(lat: float, lon: float) -> list[tuple[float, float]]:
    return [
        (lat, lon),
        (lat + HARBOR_PROBE_OFFSET_DEG, lon),
        (lat - HARBOR_PROBE_OFFSET_DEG, lon),
        (lat, lon + HARBOR_PROBE_OFFSET_DEG),
        (lat, lon - HARBOR_PROBE_OFFSET_DEG),
    ]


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
    payload = _fetch_nws_json(
        f"{NWS_ALERTS_URL}?{params}",
        timeout_sec=timeout_sec,
    )
    return parse_nws_alerts_payload(payload)


def _extract_marine_zone(payload: dict[str, Any]) -> tuple[str, str] | None:
    features = payload.get("features")
    if not isinstance(features, list):
        return None

    fallback: tuple[str, str] | None = None
    for feat in features:
        if not isinstance(feat, dict):
            continue
        props = feat.get("properties")
        if not isinstance(props, dict):
            continue

        raw_id = props.get("id") or feat.get("id") or ""
        zone_id = str(raw_id).strip().rsplit("/", 1)[-1].upper()
        if not zone_id or not zone_id.startswith(NWS_MARINE_ZONE_PREFIXES):
            continue

        zone_name = str(props.get("name") or zone_id).strip() or zone_id
        zone_type = str(props.get("type") or "").strip().lower()
        if zone_type in ("coastal", "marine"):
            return zone_id, zone_name
        if fallback is None:
            fallback = (zone_id, zone_name)

    return fallback


def parse_coastal_forecast_payload(
    payload: dict[str, Any], zone_id: str, zone_name: str
) -> dict[str, Any]:
    props = payload.get("properties")
    if not isinstance(props, dict):
        raise ValueError("NWS coastal forecast payload missing 'properties' object")

    raw_updated = props.get("updated")
    updated_utc = (
        str(raw_updated).strip()
        if raw_updated is not None and str(raw_updated).strip()
        else None
    )

    periods: list[dict[str, str]] = []
    raw_periods = props.get("periods")
    if isinstance(raw_periods, list):
        for period in raw_periods[:MAX_COASTAL_PERIODS]:
            if not isinstance(period, dict):
                continue
            name = str(period.get("name") or "").strip()
            detailed = str(period.get("detailedForecast") or "").strip()
            if name or detailed:
                periods.append({"name": name, "detailed_forecast": detailed})

    return {
        "zone_id": zone_id,
        "zone_name": zone_name,
        "updated_utc": updated_utc,
        "periods": periods,
    }


def fetch_coastal_forecast(
    lat: float, lon: float, timeout_sec: float = DEFAULT_TIMEOUT_SEC
) -> tuple[dict[str, Any] | None, str]:
    """Resolves the nearest NWS marine zone and fetches its text Coastal Waters Forecast."""
    zone: tuple[str, str] | None = None
    for probe_lat, probe_lon in _harbor_probe_points(lat, lon):
        params = urllib.parse.urlencode({"point": f"{probe_lat:.4f},{probe_lon:.4f}"})
        try:
            zones_payload = _fetch_nws_json(
                f"{NWS_ZONES_URL}?{params}",
                timeout_sec=timeout_sec,
            )
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                continue
            raise
        zone = _extract_marine_zone(zones_payload)
        if zone is not None:
            break

    if zone is None:
        return None, "unavailable"

    zone_id, zone_name = zone
    forecast_url = f"{NWS_ZONE_FORECAST_BASE_URL}/{urllib.parse.quote(zone_id)}/forecast"
    try:
        forecast_payload = _fetch_nws_json(forecast_url, timeout_sec=timeout_sec)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None, "unavailable"
        raise

    return parse_coastal_forecast_payload(forecast_payload, zone_id, zone_name), "ok"


def parse_afd_office_name(product_text: str, wfo: str) -> str:
    """Extracts and normalizes the NWS Weather Forecast Office name from AFD header lines."""
    wfo_code = str(wfo or "").strip().upper()
    fallback = f"NWS {wfo_code}" if wfo_code else "NWS"
    if not product_text:
        return fallback

    for raw_line in product_text.splitlines()[:_AFD_HEADER_SCAN_LINES]:
        cleaned = re.sub(r"\s+", " ", raw_line).strip()
        if not cleaned:
            continue
        match = _AFD_OFFICE_LINE_RE.match(cleaned)
        if match is None:
            continue
        location = match.group(1).strip()
        if not location:
            continue
        state_match = _AFD_STATE_SUFFIX_RE.match(location)
        if state_match is not None:
            city_part = state_match.group(1).rstrip(" ,")
            state = state_match.group(2).upper()
            if city_part:
                return f"NWS {city_part}, {state}"
        return f"NWS {location}"

    return fallback


def parse_afd_marine_section(product_text: str) -> str | None:
    """Extracts and reflows the `.MARINE...` section from an NWS Area Forecast Discussion."""
    if not product_text:
        return None

    header_match = _AFD_MARINE_HEADER_RE.search(product_text)
    if header_match is None:
        return None

    tail = product_text[header_match.end() :]
    end_match = _AFD_NEXT_SECTION_RE.search(tail)
    section_raw = tail[: end_match.start()] if end_match is not None else tail
    stripped = section_raw.strip()
    if not stripped:
        return None

    paragraphs: list[str] = []
    for raw_para in _PARA_BREAK_RE.split(stripped):
        cleaned = re.sub(r"\s+", " ", raw_para).strip()
        if cleaned:
            paragraphs.append(cleaned)

    if not paragraphs:
        return None
    return "\n\n".join(paragraphs)


def _resolve_wfo(lat: float, lon: float, timeout_sec: float) -> str | None:
    for probe_lat, probe_lon in _harbor_probe_points(lat, lon):
        url = f"{NWS_POINTS_URL}/{probe_lat:.4f},{probe_lon:.4f}"
        try:
            payload = _fetch_nws_json(url, timeout_sec=timeout_sec)
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                continue
            raise
        props = payload.get("properties")
        if not isinstance(props, dict):
            continue
        raw_cwa = props.get("cwa")
        wfo = str(raw_cwa or "").strip().upper()
        if wfo:
            return wfo
    return None


def fetch_marine_discussion(
    lat: float, lon: float, timeout_sec: float = DEFAULT_TIMEOUT_SEC
) -> tuple[dict[str, Any] | None, str]:
    """Resolves the issuing NWS WFO and fetches its latest AFD `.MARINE` discussion."""
    wfo = _resolve_wfo(lat, lon, timeout_sec=timeout_sec)
    if not wfo:
        return None, "unavailable"

    locations_url = f"{NWS_AFD_LOCATIONS_URL}/{urllib.parse.quote(wfo)}"
    try:
        locations_payload = _fetch_nws_json(
            locations_url,
            timeout_sec=timeout_sec,
            accept="application/ld+json",
        )
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None, "unavailable"
        raise

    graph = locations_payload.get("@graph")
    if not isinstance(graph, list) or not graph:
        return None, "unavailable"
    first_item = graph[0]
    if not isinstance(first_item, dict):
        return None, "unavailable"
    raw_product_id = str(first_item.get("@id") or "").strip()
    if not raw_product_id:
        return None, "unavailable"

    product_url = urllib.parse.urljoin("https://api.weather.gov", raw_product_id)
    try:
        product_payload = _fetch_nws_json(
            product_url,
            timeout_sec=timeout_sec,
            accept="application/ld+json",
        )
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None, "unavailable"
        raise

    product_text = product_payload.get("productText")
    if not isinstance(product_text, str):
        return None, "unavailable"

    marine_text = parse_afd_marine_section(product_text)
    if marine_text is None:
        return None, "unavailable"

    raw_issued = product_payload.get("issuanceTime")
    issued_utc = (
        str(raw_issued).strip()
        if raw_issued is not None and str(raw_issued).strip()
        else None
    )
    office_name = parse_afd_office_name(product_text, wfo)

    return {
        "wfo": wfo,
        "office_name": office_name,
        "issued_utc": issued_utc,
        "marine_text": marine_text,
    }, "ok"