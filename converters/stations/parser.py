import math
import re
from typing import Any
import xml.etree.ElementTree as ET

from shapely.geometry import Point


def _local_tag(tag: str) -> str:
    if "}" in tag:
        return tag.rsplit("}", 1)[-1]
    return tag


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


def _opt_float(val: Any) -> float | None:
    cleaned = _clean_str(val)
    if cleaned is None:
        return None
    try:
        num = float(cleaned)
    except ValueError:
        return None
    return num if math.isfinite(num) else None


def _parse_yn_flag(val: Any) -> bool:
    cleaned = _clean_str(val)
    return bool(cleaned and cleaned.lower() == "y")


def parse_ndbc_stations_root(root: ET.Element) -> list[dict[str, Any]]:
    """Parses an NDBC activestations.xml root into station metadata records."""
    records: list[dict[str, Any]] = []

    for elem in root.iter():
        if _local_tag(elem.tag) != "station":
            continue

        raw_id = _clean_str(elem.attrib.get("id"))
        if not raw_id:
            continue
        station_id = raw_id.upper()

        lat = _opt_coord(elem.attrib.get("lat"), -90.0, 90.0)
        lon = _opt_coord(elem.attrib.get("lon"), -180.0, 180.0)
        if lat is None or lon is None:
            continue

        raw_type = _clean_str(elem.attrib.get("type"))
        station_type = raw_type.lower() if raw_type else None

        records.append(
            {
                "station_id": station_id,
                "name": _clean_str(elem.attrib.get("name")),
                "owner": _clean_str(elem.attrib.get("owner")),
                "pgm": _clean_str(elem.attrib.get("pgm")),
                "station_type": station_type,
                "lat": lat,
                "lon": lon,
                "elev_m": _opt_float(elem.attrib.get("elev")),
                "has_met": _parse_yn_flag(elem.attrib.get("met")),
                "has_currents": _parse_yn_flag(elem.attrib.get("currents")),
                "has_waterquality": _parse_yn_flag(elem.attrib.get("waterquality")),
                "is_dart": _parse_yn_flag(elem.attrib.get("dart")),
                "geometry": Point(lon, lat),
            }
        )

    return records


def parse_ndbc_stations_bytes(payload: bytes) -> list[dict[str, Any]]:
    root = ET.fromstring(payload)
    return parse_ndbc_stations_root(root)


def parse_ndbc_stations_xml(xml_path: str) -> list[dict[str, Any]]:
    tree = ET.parse(xml_path)
    return parse_ndbc_stations_root(tree.getroot())