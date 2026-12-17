from dataclasses import dataclass
import math
import os
import re
from typing import Any
import xml.etree.ElementTree as ET

from shapely.geometry import Point, box


@dataclass(frozen=True)
class GeoLocation:
    lat: float | None
    lon: float | None
    feature_name: str | None
    feature_class: str | None
    state_alpha: str | None

    @property
    def has_coords(self) -> bool:
        return self.lat is not None and self.lon is not None


def _local_tag(tag: str) -> str:
    if "}" in tag:
        return tag.rsplit("}", 1)[-1]
    return tag


def _attr(elem: ET.Element, name: str) -> str | None:
    val = elem.attrib.get(name)
    if val is not None:
        return val
    for k, v in elem.attrib.items():
        if _local_tag(k) == name:
            return v
    return None


def _clean_str(val: Any) -> str | None:
    if val is None:
        return None
    s = re.sub(r"\s+", " ", str(val)).strip()
    return s if s else None


def _opt_int(val: Any) -> int | None:
    cleaned = _clean_str(val)
    if cleaned is None:
        return None
    try:
        return int(cleaned)
    except ValueError:
        return None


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


def _extract_clean_text(elem: ET.Element | None) -> str:
    if elem is None:
        return ""
    parts: list[str] = []

    def _walk(node: ET.Element) -> None:
        if _local_tag(node.tag) == "Spacer" and not node.text:
            parts.append(" ")
        if node.text:
            parts.append(node.text)
        for child in node:
            _walk(child)
            if child.tail:
                parts.append(child.tail)

    _walk(elem)
    return re.sub(r"\s+", " ", "".join(parts)).strip()


def _dedupe_preserve(items: list[str | None]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item and item not in seen:
            seen.add(item)
            out.append(item)
    return out


def _extract_geo_locations(para_elem: ET.Element) -> list[GeoLocation]:
    locs: list[GeoLocation] = []
    for elem in para_elem.iter():
        if _local_tag(elem.tag) != "CP_GEO_LOC":
            continue
        lat = _opt_coord(_attr(elem, "lat_dec"), -90.0, 90.0)
        lon = _opt_coord(_attr(elem, "long_dec"), -180.0, 180.0)
        if lat is None or lon is None:
            lat = None
            lon = None
        locs.append(
            GeoLocation(
                lat=lat,
                lon=lon,
                feature_name=_clean_str(_attr(elem, "feature_name")),
                feature_class=_clean_str(_attr(elem, "feature_class")),
                state_alpha=_clean_str(_attr(elem, "state_alpha")),
            )
        )
    return locs


def _geometry_from_coords(coords: list[tuple[float, float]]):
    unique_coords: list[tuple[float, float]] = []
    seen: set[tuple[float, float]] = set()
    for pt in coords:
        if pt not in seen:
            seen.add(pt)
            unique_coords.append(pt)

    if len(unique_coords) == 1:
        lon, lat = unique_coords[0]
        return Point(lon, lat)

    lons = [pt[0] for pt in unique_coords]
    lats = [pt[1] for pt in unique_coords]
    return box(min(lons), min(lats), max(lons), max(lats))


def _filename_volume_chapter_fallback(source_name: str | None) -> tuple[int | None, int | None]:
    if not source_name:
        return None, None
    base = os.path.basename(source_name)
    m = re.search(r"CPB(\d+)_C(\d+)", base, re.IGNORECASE)
    if not m:
        return None, None
    return int(m.group(1)), int(m.group(2))


def parse_coastpilot_root(
    root: ET.Element, source_name: str | None = None
) -> list[dict[str, Any]]:
    """Parses a NOAA Coast Pilot chapter XML root into geocoded paragraph records."""
    fallback_vol, fallback_chap = _filename_volume_chapter_fallback(source_name)

    book_elem = root if _local_tag(root.tag) == "Book" else None
    if book_elem is None:
        for elem in root.iter():
            if _local_tag(elem.tag) == "Book":
                book_elem = elem
                break

    meta_elem = book_elem if book_elem is not None else root
    volume = _opt_int(_attr(meta_elem, "Number")) or fallback_vol
    edition = _opt_int(_attr(meta_elem, "Edition"))
    year = _opt_int(_attr(meta_elem, "Year"))
    chapter_no = _opt_int(_attr(meta_elem, "ChapterNo")) or fallback_chap

    chapter_title: str | None = None
    chart_header: str | None = None
    section_header: str | None = None
    last_geo: GeoLocation | None = None

    records: list[dict[str, Any]] = []

    def _walk_elements(node: ET.Element) -> None:
        nonlocal chapter_no, chapter_title, chart_header, section_header, last_geo

        tag = _local_tag(node.tag)

        if tag == "Chapter":
            chap_attr = _opt_int(_attr(node, "ChapterNo")) or _opt_int(_attr(node, "Number"))
            if chap_attr is not None:
                chapter_no = chap_attr
            for child in node:
                _walk_elements(child)
            return

        if tag == "chapterTitle":
            chapter_title = _clean_str(_extract_clean_text(node))
            return

        if tag == "chartHeader":
            chart_header = _clean_str(_extract_clean_text(node))
            section_header = None
            last_geo = None
            return

        if tag == "paragraphHeader":
            section_header = _clean_str(_extract_clean_text(node))
            last_geo = None
            return

        if tag == "paragraph":
            para_index: str | None = None
            text_parts: list[str] = []
            for child in node:
                ctag = _local_tag(child.tag)
                if ctag == "paraIndex":
                    para_index = _clean_str(_extract_clean_text(child))
                elif ctag == "paraText":
                    txt = _extract_clean_text(child)
                    if txt:
                        text_parts.append(txt)

            text_clean = _clean_str(" ".join(text_parts))
            if not text_clean:
                return

            geo_locs = _extract_geo_locations(node)
            valid_locs = [g for g in geo_locs if g.has_coords]

            if valid_locs:
                coords = [(g.lon, g.lat) for g in valid_locs if g.lon is not None and g.lat is not None]
                geometry = _geometry_from_coords(coords)
                is_inherited = False
                place_names = _dedupe_preserve([g.feature_name for g in geo_locs])
                feature_classes = _dedupe_preserve([g.feature_class for g in geo_locs])
                states = _dedupe_preserve([g.state_alpha for g in geo_locs])
                state_alpha = ", ".join(states) if states else None
                last_geo = valid_locs[-1]
            elif last_geo is not None and last_geo.has_coords:
                assert last_geo.lon is not None and last_geo.lat is not None
                geometry = Point(last_geo.lon, last_geo.lat)
                is_inherited = True
                own_names = _dedupe_preserve([g.feature_name for g in geo_locs])
                own_classes = _dedupe_preserve([g.feature_class for g in geo_locs])
                own_states = _dedupe_preserve([g.state_alpha for g in geo_locs])
                place_names = own_names or _dedupe_preserve([last_geo.feature_name])
                feature_classes = own_classes or _dedupe_preserve([last_geo.feature_class])
                states = own_states or _dedupe_preserve([last_geo.state_alpha])
                state_alpha = ", ".join(states) if states else None
            else:
                # Section has no coordinates at all yet
                return

            records.append(
                {
                    "volume": volume,
                    "edition": edition,
                    "year": year,
                    "chapter_no": chapter_no,
                    "chapter_title": chapter_title,
                    "chart_header": chart_header,
                    "section_header": section_header,
                    "para_index": para_index,
                    "place_names": place_names,
                    "feature_classes": feature_classes,
                    "state_alpha": state_alpha,
                    "text_clean": text_clean,
                    "is_inherited_loc": is_inherited,
                    "geometry": geometry,
                }
            )
            return

        for child in node:
            _walk_elements(child)

    _walk_elements(root)
    return records


def parse_coastpilot_xml_bytes(
    payload: bytes, source_name: str | None = None
) -> list[dict[str, Any]]:
    root = ET.fromstring(payload)
    return parse_coastpilot_root(root, source_name=source_name)


def parse_coastpilot_xml(xml_path: str) -> list[dict[str, Any]]:
    tree = ET.parse(xml_path)
    return parse_coastpilot_root(tree.getroot(), source_name=xml_path)