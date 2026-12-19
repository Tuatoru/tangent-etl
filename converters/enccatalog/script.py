import os
import tempfile
from typing import Any
import urllib.request

import geopandas as gpd
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

try:
    from .parser import parse_enc_catalog_xml
except ImportError:
    from converters.enccatalog.parser import parse_enc_catalog_xml

ENC_CATALOG_URL = "https://charts.noaa.gov/ENCs/ENCProdCat_19115.xml"
DEFAULT_INPUT_DIR = "data/input/enccatalog"
DEFAULT_CATALOG_FILENAME = "ENCProdCat_19115.xml"
DEFAULT_TIMEOUT_SEC = 60.0
USER_AGENT = "tangent-etl/1.0"

SCHEMA_COLUMNS = [
    "cell_name",
    "usage_band",
    "usage_band_name",
    "title",
    "edition",
    "progress_status",
    "revision_date",
    "publication_date",
    "catalog_timestamp_utc",
    "scale_denominator",
    "coast_guard_districts",
    "states",
    "regions",
    "download_url",
    "zip_timestamp_utc",
    "transfer_size_mb",
    "has_geometry",
    "panel_count",
    "crosses_antimeridian",
    "min_lon",
    "min_lat",
    "max_lon",
    "max_lat",
    "centroid_lon",
    "centroid_lat",
    "geometry",
]

_STR_COLS = (
    "cell_name",
    "usage_band_name",
    "title",
    "edition",
    "progress_status",
    "revision_date",
    "publication_date",
    "catalog_timestamp_utc",
    "download_url",
    "zip_timestamp_utc",
)
_INT_COLS = ("usage_band", "scale_denominator", "panel_count")
_FLOAT_COLS = (
    "transfer_size_mb",
    "min_lon",
    "min_lat",
    "max_lon",
    "max_lat",
    "centroid_lon",
    "centroid_lat",
)
_BOOL_COLS = ("has_geometry", "crosses_antimeridian")
_LIST_COLS = ("coast_guard_districts", "states", "regions")


def download_catalog(
    dest_path: str | None = None,
    url: str = ENC_CATALOG_URL,
    input_dir: str = DEFAULT_INPUT_DIR,
    timeout_sec: float = DEFAULT_TIMEOUT_SEC,
    status_callback=print,
) -> str:
    """Downloads the NOAA ENC Product Catalog XML atomically to disk."""
    if dest_path:
        clean_dest = dest_path.replace("\\", "/")
        target_path = (
            clean_dest
            if clean_dest.lower().endswith(".xml")
            else os.path.join(clean_dest, DEFAULT_CATALOG_FILENAME).replace("\\", "/")
        )
    else:
        target_path = os.path.join(input_dir, DEFAULT_CATALOG_FILENAME).replace(
            "\\", "/"
        )

    target_dir = os.path.dirname(target_path) or "."
    os.makedirs(target_dir, exist_ok=True)

    status_callback(f"Downloading NOAA ENC Product Catalog: {url} -> {target_path}")
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
        payload = resp.read()

    fd, tmp_path = tempfile.mkstemp(
        prefix=".enc_catalog_", suffix=".xml.tmp", dir=target_dir
    )
    os.close(fd)
    try:
        with open(tmp_path, "wb") as out:
            out.write(payload)
        os.replace(tmp_path, target_path)
    except Exception:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise

    return target_path


def build_geodataframe(records: list[dict[str, Any]]) -> gpd.GeoDataFrame:
    if not records:
        empty_data: dict[str, Any] = {}
        for col in _STR_COLS:
            empty_data[col] = (
                pd.Series([], dtype=pd.ArrowDtype(pa.string()))
                if hasattr(pd, "ArrowDtype")
                else pd.Series(dtype="string")
            )
        for col in _INT_COLS:
            empty_data[col] = pd.Series(dtype="Int64")
        for col in _FLOAT_COLS:
            empty_data[col] = pd.Series(dtype="float64")
        for col in _BOOL_COLS:
            empty_data[col] = pd.Series(dtype="bool")
        for col in _LIST_COLS:
            empty_data[col] = pd.Series([], dtype="object")
        empty_data["geometry"] = gpd.GeoSeries([], crs="EPSG:4326")
        return gpd.GeoDataFrame(empty_data, geometry="geometry", crs="EPSG:4326")

    df = pd.DataFrame(records)
    for col in SCHEMA_COLUMNS:
        if col not in df.columns:
            df[col] = None
    df = df[SCHEMA_COLUMNS].copy()

    for col in _STR_COLS:
        cleaned = [None if pd.isna(v) else str(v) for v in df[col].tolist()]
        if hasattr(pd, "ArrowDtype"):
            df[col] = pd.Series(
                cleaned,
                index=df.index,
                dtype=pd.ArrowDtype(pa.string()),
            )
        else:
            df[col] = pd.Series(cleaned, index=df.index, dtype="string")

    for col in _INT_COLS:
        df[col] = pd.to_numeric(df[col], errors="coerce").astype("Int64")

    for col in _FLOAT_COLS:
        df[col] = pd.to_numeric(df[col], errors="coerce").astype("float64")

    for col in _BOOL_COLS:
        df[col] = pd.Series(
            [
                bool(v) if v is not None and not pd.isna(v) else False
                for v in df[col].tolist()
            ],
            index=df.index,
            dtype="bool",
        )

    for col in _LIST_COLS:
        cleaned = [
            [str(item) for item in val] if isinstance(val, (list, tuple)) else []
            for val in df[col].tolist()
        ]
        df[col] = pd.Series(cleaned, index=df.index, dtype="object")

    df = df.sort_values(
        by=["usage_band", "cell_name"],
        ascending=[True, True],
        na_position="last",
    ).reset_index(drop=True)

    geometries = gpd.GeoSeries(df["geometry"].tolist(), index=df.index, crs="EPSG:4326")
    df["geometry"] = geometries

    return gpd.GeoDataFrame(df, geometry="geometry", crs="EPSG:4326")


def _ensure_list_string_arrow_types(parquet_path: str) -> None:
    schema = pq.read_schema(parquet_path)
    target_type = pa.list_(pa.string())
    needs_cast = [
        i
        for i, field in enumerate(schema)
        if field.name in _LIST_COLS
        and (
            (pa.types.is_list(field.type) and pa.types.is_null(field.type.value_type))
            or pa.types.is_null(field.type)
        )
    ]
    if not needs_cast:
        return

    table = pq.read_table(parquet_path)
    for idx in needs_cast:
        col = table.column(idx)
        col_name = table.schema.field(idx).name
        if len(table) == 0:
            cast_col = pa.chunked_array([], type=target_type)
        elif pa.types.is_null(col.type):
            cast_col = pa.array([[] for _ in range(len(table))], type=target_type)
        else:
            cast_col = col.cast(target_type)
        table = table.set_column(idx, col_name, cast_col)
    pq.write_table(table, parquet_path)


def write_geoparquet(
    gdf: gpd.GeoDataFrame, output_path: str, status_callback=print
) -> str:
    clean_out = output_path.replace("\\", "/")
    parquet_out = (
        clean_out
        if clean_out.endswith(".parquet")
        else os.path.join(clean_out, "enc_catalog.parquet").replace("\\", "/")
    )
    target_dir = os.path.dirname(parquet_out) or "."
    os.makedirs(target_dir, exist_ok=True)

    status_callback(f"Writing ENC Catalog GeoParquet ({len(gdf)} rows): {parquet_out}")
    fd, tmp_path = tempfile.mkstemp(
        prefix=".enc_catalog_", suffix=".parquet.tmp", dir=target_dir
    )
    os.close(fd)
    try:
        gdf.to_parquet(tmp_path, index=False, schema_version="1.0.0")
        _ensure_list_string_arrow_types(tmp_path)
        os.replace(tmp_path, parquet_out)
    except Exception:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise

    return parquet_out


def convert(
    input_path: str,
    output_path: str | None = None,
    output_root: str = "data/output",
    status_callback=print,
) -> int:
    clean_in = input_path.replace("\\", "/")
    if not os.path.isfile(clean_in):
        raise FileNotFoundError(f"ENC catalog XML file does not exist: {input_path}")

    status_callback(
        f"Reading NOAA ENC Product Catalog XML: {os.path.basename(clean_in)}..."
    )
    records = parse_enc_catalog_xml(clean_in)
    gdf = build_geodataframe(records)

    target_path = (
        output_path
        if output_path
        else os.path.join(output_root, "enccatalog", "enc_catalog.parquet")
    )
    write_geoparquet(gdf, target_path, status_callback=status_callback)
    status_callback(f"ENC Product Catalog conversion complete ({len(gdf)} cells).")
    return len(gdf)