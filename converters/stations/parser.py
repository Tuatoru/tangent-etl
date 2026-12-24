import json
import math
import re
from typing import Any

from shapely.geometry import Point

VALID_STATION_KINDS = ("tide", "current")


def _clean_str(val: Any) -> str | None:
    if val is None:
        return None
    cleaned = re.sub(r"\s+", " ", str(val)).strip()
    return cleaned if cleaned else None


def _opt_coord(val: Any, min_val: float, max_val: float) -> float | None:
    cleaned = _clean_str(val)
    if cleaned is None:
        return None
    try:
        num = float(cleaned)
    except ValueError:
        return None
    if not math.isfinite(num) or num < min_val or num > max_val:
        return None
    return num


def parse_coops_stations_payload(
    payload: dict[str, Any], station_kind: str
) -> list[dict[str, Any]]:
    """Parses a NOAA CO-OPS MDAPI stations.json payload into normalized records."""
    kind = station_kind.strip().lower()
    if kind not in VALID_STATION_KINDS:
        raise ValueError(f"Invalid CO-OPS station_kind: {station_kind!r}")

    stations = payload.get("stations")
    if not isinstance(stations, list):
        return []

    records: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for stn in stations:
        if not isinstance(stn, dict):
            continue

        raw_id = _clean_str(stn.get("id"))
        if not raw_id:
            continue
        station_id = raw_id.upper()
        if station_id in seen_ids:
            continue

        lat = _opt_coord(stn.get("lat"), -90.0, 90.0)
        raw_lon = stn.get("lng") if stn.get("lng") is not None else stn.get("lon")
        lon = _opt_coord(raw_lon, -180.0, 180.0)
        if lat is None or lon is None:
            continue

        seen_ids.add(station_id)
        name = _clean_str(stn.get("name")) or station_id
        state = _clean_str(stn.get("state"))
        raw_type = _clean_str(stn.get("type"))
        station_type = raw_type.upper() if raw_type else None

        records.append(
            {
                "station_id": station_id,
                "name": name,
                "state": state.upper() if state else None,
                "station_kind": kind,
                "station_type": station_type,
                "lat": lat,
                "lon": lon,
                "geometry": Point(lon, lat),
            }
        )

    return records


def parse_coops_stations_bytes(
    payload: bytes, station_kind: str
) -> list[dict[str, Any]]:
    data = json.loads(payload.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Expected CO-OPS stations JSON object")
    return parse_coops_stations_payload(data, station_kind)


def parse_coops_stations_json(
    json_path: str, station_kind: str
) -> list[dict[str, Any]]:
    with open(json_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError(f"Expected CO-OPS stations JSON object in {json_path}")
    return parse_coops_stations_payload(data, station_kind)


def deduplicate_station_records(
    records: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Deduplicates combined CO-OPS records by (station_kind, station_id)."""
    deduped: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for rec in records:
        key = (str(rec.get("station_kind") or ""), str(rec.get("station_id") or ""))
        if not key[0] or not key[1] or key in seen:
            continue
        seen.add(key)
        deduped.append(rec)
    return deduped


# Legacy aliases so unedited package __init__.py re-exports do not fail on import.
parse_ndbc_stations_bytes = parse_coops_stations_bytes
parse_ndbc_stations_xml = parse_coops_stations_json