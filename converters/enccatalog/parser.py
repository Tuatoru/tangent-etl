import math
import re
from typing import Any
import xml.etree.ElementTree as ET

from shapely.geometry import MultiPolygon, Polygon

_ISO_DATE_PREFIX_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})")
_ZIP_TIMESTAMP_RE = re.compile(
    r"zipfile\s+date\s+and\s+time\s*:\s*([^\r\n]+)", re.IGNORECASE
)

_KEYWORD_PREFIXES = {
    "coast guard district:": "coast_guard_districts",
    "state:": "states",
    "region:": "regions",
}

USAGE_BAND_NAMES = {
    1: "Overview",
    2: "General",
    3: "Coastal",
    4: "Approach",
    5: "Harbour",
    6: "Berthing",
}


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


def _opt_float(val: Any) -> float | None:
    cleaned = _clean_str(val)
    if cleaned is None:
        return None
    try:
        num = float(cleaned)
    except ValueError:
        return None
    return num if math.isfinite(num) else None


def _find_child(elem: ET.Element | None, tag_name: str) -> ET.Element | None:
    if elem is None:
        return None
    for child in elem:
        if _local_tag(child.tag) == tag_name:
            return child
    return None


def _find_children(elem: ET.Element | None, tag_name: str) -> list[ET.Element]:
    if elem is None:
        return []
    return [child for child in elem if _local_tag(child.tag) == tag_name]


def _find_path(elem: ET.Element | None, *path: str) -> ET.Element | None:
    curr = elem
    for tag_name in path:
        curr = _find_child(curr, tag_name)
        if curr is None:
            return None
    return curr


def _text_of(elem: ET.Element | None) -> str | None:
    if elem is None:
        return None
    return _clean_str("".join(elem.itertext()))


def _dedupe_preserve(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item and item not in seen:
            seen.add(item)
            out.append(item)
    return out


def _normalize_iso_date(val: str | None) -> str | None:
    cleaned = _clean_str(val)
    if not cleaned:
        return None
    m = _ISO_DATE_PREFIX_RE.match(cleaned)
    return m.group(1) if m else cleaned


def _parse_usage_band(cell_name: str | None) -> int | None:
    if not cell_name or len(cell_name) < 3:
        return None
    ch = cell_name[2]
    if "1" <= ch <= "6":
        return int(ch)
    return None


def _parse_dates(ci_citation: ET.Element | None) -> tuple[str | None, str | None]:
    revision_date: str | None = None
    publication_date: str | None = None

    for date_wrapper in _find_children(ci_citation, "date"):
        ci_date = _find_child(date_wrapper, "CI_Date")
        if ci_date is None:
            continue

        date_type_code = _find_path(ci_date, "dateType", "CI_DateTypeCode")
        code_val = (
            _clean_str(_attr(date_type_code, "codeListValue"))
            if date_type_code is not None
            else None
        )
        if not code_val:
            code_val = _text_of(date_type_code)
        code_norm = code_val.lower() if code_val else ""

        date_container = _find_child(ci_date, "date")
        raw_date = _text_of(_find_child(date_container, "Date")) or _text_of(
            _find_child(date_container, "DateTime")
        )
        norm_date = _normalize_iso_date(raw_date)
        if not norm_date:
            continue

        if code_norm == "revision" and revision_date is None:
            revision_date = norm_date
        elif code_norm == "publication" and publication_date is None:
            publication_date = norm_date

    return revision_date, publication_date


def _parse_progress_status(data_ident: ET.Element | None) -> str | None:
    code_elem = _find_path(data_ident, "status", "MD_ProgressCode")
    if code_elem is None:
        return None
    return _clean_str(_attr(code_elem, "codeListValue")) or _text_of(code_elem)


def _parse_keywords(
    data_ident: ET.Element | None,
) -> tuple[list[str], list[str], list[str]]:
    buckets: dict[str, list[str]] = {
        "coast_guard_districts": [],
        "states": [],
        "regions": [],
    }

    for dk in _find_children(data_ident, "descriptiveKeywords"):
        md_kw = _find_child(dk, "MD_Keywords")
        for kw in _find_children(md_kw, "keyword"):
            raw = _text_of(_find_child(kw, "CharacterString")) or _text_of(kw)
            if not raw:
                continue
            low = raw.lower()
            for prefix, bucket_name in _KEYWORD_PREFIXES.items():
                if low.startswith(prefix):
                    value = _clean_str(raw[len(prefix) :])
                    if value:
                        buckets[bucket_name].append(value)
                    break

    return (
        _dedupe_preserve(buckets["coast_guard_districts"]),
        _dedupe_preserve(buckets["states"]),
        _dedupe_preserve(buckets["regions"]),
    )


def _parse_ring_coords(ring_elem: ET.Element | None) -> list[tuple[float, float]] | None:
    if ring_elem is None:
        return None

    coords: list[tuple[float, float]] = []
    pos_elems = [
        elem for elem in ring_elem.iter() if _local_tag(elem.tag) == "pos"
    ]

    if pos_elems:
        for pos_elem in pos_elems:
            raw = _text_of(pos_elem)
            if not raw:
                continue
            parts = raw.split()
            if len(parts) < 2:
                return None
            lat = _opt_float(parts[0])
            lon = _opt_float(parts[1])
            if (
                lat is None
                or lon is None
                or not (-90.0 <= lat <= 90.0)
                or not (-360.0 <= lon <= 360.0)
            ):
                return None
            # GML pos is (lat, lon); Shapely requires (lon, lat).
            coords.append((lon, lat))
    else:
        pos_list_elem = next(
            (elem for elem in ring_elem.iter() if _local_tag(elem.tag) == "posList"),
            None,
        )
        if pos_list_elem is None:
            return None
        raw = _text_of(pos_list_elem)
        if not raw:
            return None
        tokens = raw.split()
        if len(tokens) < 6 or len(tokens) % 2 != 0:
            return None
        for i in range(0, len(tokens), 2):
            lat = _opt_float(tokens[i])
            lon = _opt_float(tokens[i + 1])
            if (
                lat is None
                or lon is None
                or not (-90.0 <= lat <= 90.0)
                or not (-360.0 <= lon <= 360.0)
            ):
                return None
            coords.append((lon, lat))

    if len(set(coords)) < 3:
        return None
    if coords[0] != coords[-1]:
        coords.append(coords[0])
    if len(coords) < 4:
        return None
    return coords


def _parse_polygon_elem(poly_elem: ET.Element) -> Polygon | None:
    ext_elem = _find_child(poly_elem, "exterior")
    if ext_elem is not None:
        ext_ring = _find_child(ext_elem, "LinearRing")
    else:
        ext_ring = next(
            (e for e in poly_elem.iter() if _local_tag(e.tag) == "LinearRing"),
            None,
        )

    shell = _parse_ring_coords(ext_ring)
    if shell is None:
        return None

    holes: list[list[tuple[float, float]]] = []
    for int_elem in _find_children(poly_elem, "interior"):
        hole_ring = _find_child(int_elem, "LinearRing")
        hole_coords = _parse_ring_coords(hole_ring)
        if hole_coords is not None:
            holes.append(hole_coords)

    poly = Polygon(shell, holes or None)
    if poly.is_empty:
        return None
    return poly


def _parse_extent_geometry(
    data_ident: ET.Element | None,
) -> Polygon | MultiPolygon | None:
    if data_ident is None:
        return None

    polygons: list[Polygon] = []
    for extent_wrapper in _find_children(data_ident, "extent"):
        poly_elems = [
            elem
            for elem in extent_wrapper.iter()
            if _local_tag(elem.tag) == "Polygon"
        ]
        if poly_elems:
            for poly_elem in poly_elems:
                poly = _parse_polygon_elem(poly_elem)
                if poly is not None:
                    polygons.append(poly)
        else:
            for ring_elem in extent_wrapper.iter():
                if _local_tag(ring_elem.tag) == "LinearRing":
                    shell = _parse_ring_coords(ring_elem)
                    if shell is not None:
                        poly = Polygon(shell)
                        if not poly.is_empty:
                            polygons.append(poly)

    if not polygons:
        return None
    if len(polygons) == 1:
        return polygons[0]
    return MultiPolygon(polygons)


def _compute_spatial_summary(
    geometry: Polygon | MultiPolygon | None,
) -> dict[str, Any]:
    if geometry is None or geometry.is_empty:
        return {
            "has_geometry": False,
            "panel_count": 0,
            "crosses_antimeridian": False,
            "min_lon": None,
            "min_lat": None,
            "max_lon": None,
            "max_lat": None,
            "centroid_lon": None,
            "centroid_lat": None,
        }

    min_lon, min_lat, max_lon, max_lat = geometry.bounds
    centroid = geometry.centroid
    panel_count = len(geometry.geoms) if isinstance(geometry, MultiPolygon) else 1

    return {
        "has_geometry": True,
        "panel_count": panel_count,
        "crosses_antimeridian": bool(min_lon < -180.0 or max_lon > 180.0),
        "min_lon": float(min_lon),
        "min_lat": float(min_lat),
        "max_lon": float(max_lon),
        "max_lat": float(max_lat),
        "centroid_lon": float(centroid.x),
        "centroid_lat": float(centroid.y),
    }


def _parse_distribution_info(
    md_elem: ET.Element,
) -> tuple[str | None, str | None, float | None]:
    dist_info = _find_path(md_elem, "distributionInfo", "MD_Distribution")
    if dist_info is None:
        return None, None, None

    download_url: str | None = None
    zip_timestamp_utc: str | None = None
    transfer_size_mb: float | None = None

    for elem in dist_info.iter():
        tag = _local_tag(elem.tag)
        if tag == "transferSize" and transfer_size_mb is None:
            transfer_size_mb = _opt_float(
                _text_of(_find_child(elem, "Real")) or _text_of(elem)
            )
        elif tag == "CI_OnlineResource":
            if download_url is None:
                url_elem = _find_path(elem, "linkage", "URL")
                candidate_url = _text_of(url_elem)
                if candidate_url:
                    download_url = candidate_url
            if zip_timestamp_utc is None:
                desc_elem = _find_path(elem, "description", "CharacterString")
                desc_text = _text_of(desc_elem)
                if desc_text:
                    m = _ZIP_TIMESTAMP_RE.search(desc_text)
                    if m:
                        zip_timestamp_utc = _clean_str(m.group(1))

    return download_url, zip_timestamp_utc, transfer_size_mb


def _iter_metadata_elements(root: ET.Element):
    if _local_tag(root.tag) == "MD_Metadata":
        yield root
        return

    stack = [root]
    while stack:
        node = stack.pop()
        if _local_tag(node.tag) == "MD_Metadata":
            yield node
            continue
        for child in reversed(list(node)):
            stack.append(child)


def parse_enc_catalog_root(root: ET.Element) -> list[dict[str, Any]]:
    """Parses a NOAA ENC Product Catalog (ISO 19115/19139) XML root."""
    records: list[dict[str, Any]] = []

    for md_elem in _iter_metadata_elements(root):
        date_stamp_elem = _find_child(md_elem, "dateStamp")
        catalog_timestamp_utc = _text_of(
            _find_child(date_stamp_elem, "DateTime")
        ) or _text_of(_find_child(date_stamp_elem, "Date"))

        data_ident = _find_path(
            md_elem, "identificationInfo", "MD_DataIdentification"
        )
        ci_citation = _find_path(data_ident, "citation", "CI_Citation")

        cell_name = _text_of(_find_path(ci_citation, "title", "CharacterString"))
        usage_band = _parse_usage_band(cell_name)
        usage_band_name = (
            USAGE_BAND_NAMES.get(usage_band) if usage_band is not None else None
        )
        title = _text_of(_find_path(ci_citation, "alternateTitle", "CharacterString"))
        edition = _text_of(_find_path(ci_citation, "edition", "CharacterString"))
        revision_date, publication_date = _parse_dates(ci_citation)
        progress_status = _parse_progress_status(data_ident)

        scale_denominator = _opt_int(
            _text_of(
                _find_path(
                    data_ident,
                    "spatialResolution",
                    "MD_Resolution",
                    "equivalentScale",
                    "MD_RepresentativeFraction",
                    "denominator",
                    "Integer",
                )
            )
        )

        coast_guard_districts, states, regions = _parse_keywords(data_ident)
        download_url, zip_timestamp_utc, transfer_size_mb = _parse_distribution_info(
            md_elem
        )
        geometry = _parse_extent_geometry(data_ident)
        spatial_summary = _compute_spatial_summary(geometry)

        records.append(
            {
                "cell_name": cell_name,
                "usage_band": usage_band,
                "usage_band_name": usage_band_name,
                "title": title,
                "edition": edition,
                "progress_status": progress_status,
                "revision_date": revision_date,
                "publication_date": publication_date,
                "catalog_timestamp_utc": catalog_timestamp_utc,
                "scale_denominator": scale_denominator,
                "coast_guard_districts": coast_guard_districts,
                "states": states,
                "regions": regions,
                "download_url": download_url,
                "zip_timestamp_utc": zip_timestamp_utc,
                "transfer_size_mb": transfer_size_mb,
                **spatial_summary,
                "geometry": geometry,
            }
        )

    return records


def parse_enc_catalog_bytes(payload: bytes) -> list[dict[str, Any]]:
    root = ET.fromstring(payload)
    return parse_enc_catalog_root(root)


def parse_enc_catalog_xml(xml_path: str) -> list[dict[str, Any]]:
    tree = ET.parse(xml_path)
    return parse_enc_catalog_root(tree.getroot())