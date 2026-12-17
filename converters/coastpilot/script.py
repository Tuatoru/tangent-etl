from collections import defaultdict
import fnmatch
import os
from typing import Any
import zipfile

import geopandas as gpd
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

try:
    from .parser import parse_coastpilot_xml, parse_coastpilot_xml_bytes
except ImportError:
    from converters.coastpilot.parser import (
        parse_coastpilot_xml,
        parse_coastpilot_xml_bytes,
    )

SCHEMA_COLUMNS = [
    "volume",
    "edition",
    "year",
    "chapter_no",
    "chapter_title",
    "chart_header",
    "section_header",
    "para_index",
    "place_names",
    "feature_classes",
    "state_alpha",
    "text_clean",
    "is_inherited_loc",
    "geometry",
]

_INT_COLS = ("volume", "edition", "year", "chapter_no")
_STR_COLS = (
    "chapter_title",
    "chart_header",
    "section_header",
    "para_index",
    "state_alpha",
    "text_clean",
)
_LIST_COLS = ("place_names", "feature_classes")
_BOOL_COLS = ("is_inherited_loc",)


def _is_chapter_xml(filename: str) -> bool:
    base = os.path.basename(filename)
    return fnmatch.fnmatch(base.lower(), "cpb*_c*.xml")


def _iter_chapter_records(
    input_path: str, status_callback=print
) -> list[dict[str, Any]]:
    clean_in = input_path.replace("\\", "/")
    all_records: list[dict[str, Any]] = []

    if os.path.isfile(clean_in) and zipfile.is_zipfile(clean_in):
        status_callback(f"Reading Coast Pilot ZIP archive: {os.path.basename(clean_in)}...")
        with zipfile.ZipFile(clean_in, "r") as zf:
            members = sorted(
                m
                for m in zf.namelist()
                if not m.endswith("/")
                and not m.startswith("__MACOSX/")
                and _is_chapter_xml(m)
            )
            for member in members:
                payload = zf.read(member)
                recs = parse_coastpilot_xml_bytes(payload, source_name=member)
                status_callback(f"Parsed {os.path.basename(member)}: {len(recs)} geocoded paragraphs")
                all_records.extend(recs)
        return all_records

    if os.path.isdir(clean_in):
        xml_paths: list[str] = []
        for entry in sorted(os.listdir(clean_in)):
            full = os.path.join(clean_in, entry)
            if os.path.isfile(full) and _is_chapter_xml(entry):
                xml_paths.append(full)

        if not xml_paths:
            for root_dir, _, files in os.walk(clean_in):
                for entry in sorted(files):
                    if _is_chapter_xml(entry):
                        xml_paths.append(os.path.join(root_dir, entry))
            xml_paths.sort()

        for path in xml_paths:
            recs = parse_coastpilot_xml(path)
            status_callback(f"Parsed {os.path.basename(path)}: {len(recs)} geocoded paragraphs")
            all_records.extend(recs)
        return all_records

    if os.path.isfile(clean_in):
        recs = parse_coastpilot_xml(clean_in)
        status_callback(f"Parsed {os.path.basename(clean_in)}: {len(recs)} geocoded paragraphs")
        all_records.extend(recs)
        return all_records

    raise FileNotFoundError(f"Coast Pilot input path does not exist: {input_path}")


def build_geodataframe(records: list[dict[str, Any]]) -> gpd.GeoDataFrame:
    if not records:
        empty_data: dict[str, Any] = {}
        for col in _INT_COLS:
            empty_data[col] = pd.Series(dtype="Int64")
        for col in _STR_COLS:
            empty_data[col] = (
                pd.Series([], dtype=pd.ArrowDtype(pa.string()))
                if hasattr(pd, "ArrowDtype")
                else pd.Series(dtype="string")
            )
        for col in _LIST_COLS:
            empty_data[col] = pd.Series([], dtype="object")
        for col in _BOOL_COLS:
            empty_data[col] = pd.Series(dtype="bool")
        empty_data["geometry"] = gpd.GeoSeries([], crs="EPSG:4326")
        return gpd.GeoDataFrame(empty_data, geometry="geometry", crs="EPSG:4326")

    df = pd.DataFrame(records)
    for col in SCHEMA_COLUMNS:
        if col not in df.columns:
            df[col] = None
    df = df[SCHEMA_COLUMNS].copy()

    for col in _INT_COLS:
        df[col] = pd.to_numeric(df[col], errors="coerce").astype("Int64")

    for col in _STR_COLS:
        cleaned = [None if pd.isna(v) else str(v) for v in df[col].tolist()]
        if hasattr(pd, "ArrowDtype"):
            df[col] = pd.Series(
                cleaned,
                index=df.index,
                dtype=pd.ArrowDtype(pa.string()),
            )
        else:
            df[col] = df[col].astype("string")

    for col in _LIST_COLS:
        cleaned = [
            [str(item) for item in val] if isinstance(val, (list, tuple)) else []
            for val in df[col].tolist()
        ]
        df[col] = pd.Series(cleaned, index=df.index, dtype="object")

    for col in _BOOL_COLS:
        df[col] = df[col].fillna(False).astype("bool")

    return gpd.GeoDataFrame(df, geometry="geometry", crs="EPSG:4326")


def _ensure_list_string_arrow_types(parquet_path: str) -> None:
    schema = pq.read_schema(parquet_path)
    needs_cast = [
        i
        for i, field in enumerate(schema)
        if field.name in _LIST_COLS
        and pa.types.is_list(field.type)
        and pa.types.is_null(field.type.value_type)
    ]
    if not needs_cast:
        return

    table = pq.read_table(parquet_path)
    for idx in needs_cast:
        col_name = table.schema.field(idx).name
        table = table.set_column(
            idx, col_name, pa.cast(table.column(idx), pa.list_(pa.string()))
        )
    pq.write_table(table, parquet_path)


def write_geoparquet(
    gdf: gpd.GeoDataFrame, output_path: str, status_callback=print
) -> str:
    clean_out = output_path.replace("\\", "/")
    parquet_out = (
        clean_out
        if clean_out.endswith(".parquet")
        else os.path.join(clean_out, "data.parquet").replace("\\", "/")
    )
    os.makedirs(os.path.dirname(parquet_out), exist_ok=True)
    status_callback(f"Writing Coast Pilot GeoParquet ({len(gdf)} rows): {parquet_out}")
    gdf.to_parquet(parquet_out, index=False, schema_version="1.0.0")
    _ensure_list_string_arrow_types(parquet_out)
    return parquet_out


def convert(
    input_path: str, output_root: str = "data/output", status_callback=print
) -> dict[int, int]:
    records = _iter_chapter_records(input_path, status_callback=status_callback)
    if not records:
        status_callback(f"No geocoded Coast Pilot paragraphs found in {input_path}; skipping.")
        return {}

    by_volume: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for rec in records:
        vol = rec.get("volume")
        vol_key = int(vol) if vol is not None else 0
        by_volume[vol_key].append(rec)

    counts: dict[int, int] = {}
    for vol, vol_records in sorted(by_volume.items()):
        gdf = build_geodataframe(vol_records)
        out_parquet = os.path.join(
            output_root, "coastpilot", f"vol={vol}", "data.parquet"
        )
        write_geoparquet(gdf, out_parquet, status_callback=status_callback)
        counts[vol] = len(gdf)

    status_callback(f"Coast Pilot conversion complete: {counts}")
    return counts