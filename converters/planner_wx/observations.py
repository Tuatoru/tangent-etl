from typing import Any
import urllib.error
import urllib.parse
import urllib.request

try:
    from ..brief.weather import FEET_PER_METER
except ImportError:
    from converters.brief.weather import FEET_PER_METER

NDBC_REALTIME_BASE_URL = "https://www.ndbc.noaa.gov/data/realtime2"
KNOTS_PER_MPS = 1.943844
DEFAULT_TIMEOUT_SEC = 15.0
USER_AGENT = "tangent-etl/1.0"


def _parse_float(token: str | None) -> float | None:
    if token is None:
        return None
    cleaned = token.strip()
    if not cleaned or cleaned.upper() == "MM":
        return None
    try:
        return float(cleaned)
    except ValueError:
        return None


def _parse_int_round(token: str | None) -> int | None:
    val = _parse_float(token)
    return int(round(val)) if val is not None else None


def _c_to_f(celsius: float | None) -> float | None:
    if celsius is None:
        return None
    return round(celsius * 9.0 / 5.0 + 32.0, 1)


def _format_obs_time(row: dict[str, str]) -> str | None:
    try:
        year = int(row.get("YY", ""))
        month = int(row.get("MM", ""))
        day = int(row.get("DD", ""))
        hour = int(row.get("hh", ""))
        minute = int(row.get("mm", ""))
    except ValueError:
        return None
    if year < 100:
        year += 2000
    return f"{year:04d}-{month:02d}-{day:02d}T{hour:02d}:{minute:02d}:00Z"


def parse_station_observation_txt(
    raw_text: str, station_id: str
) -> dict[str, Any] | None:
    """Parses the latest NDBC realtime2/.txt observation row into marine units."""
    clean_id = station_id.strip().upper()
    if not clean_id or not raw_text:
        return None

    headers: list[str] | None = None
    data_tokens: list[str] | None = None

    for line in raw_text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("#"):
            candidate = stripped.lstrip("#").split()
            if headers is None and len(candidate) >= 5 and candidate[0] in ("YY", "YYYY"):
                headers = candidate
            continue
        if headers is not None:
            data_tokens = stripped.split()
            break

    if headers is None or data_tokens is None or len(data_tokens) < 5:
        return None

    row = {
        headers[i]: data_tokens[i]
        for i in range(min(len(headers), len(data_tokens)))
    }

    observed_at_utc = _format_obs_time(row)
    if observed_at_utc is None:
        return None

    wspd_mps = _parse_float(row.get("WSPD"))
    gst_mps = _parse_float(row.get("GST"))
    wvht_m = _parse_float(row.get("WVHT"))
    dpd_s = _parse_float(row.get("DPD"))
    pres_hpa = _parse_float(row.get("PRES"))

    return {
        "station_id": clean_id,
        "observed_at_utc": observed_at_utc,
        "wind_kt": round(wspd_mps * KNOTS_PER_MPS, 1) if wspd_mps is not None else None,
        "gust_kt": round(gst_mps * KNOTS_PER_MPS, 1) if gst_mps is not None else None,
        "wind_dir_deg": _parse_int_round(row.get("WDIR")),
        "wave_height_ft": (
            round(wvht_m * FEET_PER_METER, 1) if wvht_m is not None else None
        ),
        "wave_period_sec": round(dpd_s, 1) if dpd_s is not None else None,
        "wave_dir_deg": _parse_int_round(row.get("MWD")),
        "pressure_hpa": round(pres_hpa, 1) if pres_hpa is not None else None,
        "water_temp_f": _c_to_f(_parse_float(row.get("WTMP"))),
        "air_temp_f": _c_to_f(_parse_float(row.get("ATMP"))),
    }


def fetch_station_observation(
    station_id: str, timeout_sec: float = DEFAULT_TIMEOUT_SEC
) -> dict[str, Any] | None:
    """Fetches and parses the latest NDBC realtime observation for station_id."""
    clean_id = station_id.strip().upper()
    if not clean_id:
        return None

    url = f"{NDBC_REALTIME_BASE_URL.rstrip('/')}/{urllib.parse.quote(clean_id)}.txt"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            raw_text = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise

    return parse_station_observation_txt(raw_text, clean_id)