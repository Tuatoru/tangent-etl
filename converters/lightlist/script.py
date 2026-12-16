import os
import pandas as pd
import geopandas as gpd

try:
    from .enrich import enrich
except ImportError:
    from converters.lightlist.enrich import enrich

# Explicit numeric columns in the USCG Light List GeoJSON schema
_FLOAT_COLS = {
    "LIGHT_LIST_NUMBER",
    "RIVER_MILE",
    "STRUCTURE_HEIGHT",
    "TOWER_HEIGHT",
    "ATONIX_DATE",
    "LIGHT_NOM_RANGE",
    "LIGHT_FOCAL_PLANE",
    "LSYS_UID",
    "DECIMAL_LONGITUDE",
    "DECIMAL_LATITUDE",
}

_INT_COLS = {
    "ESRI_OID",
    "LLEN_UID",
    "AID_UID",
    "NAID_UID",
    "ATU",
    "WTRW_UID",
    "DISTRICT_REVISION_DATE",
    "CREATE_DATE",
    "MODIFIED_DATE",
    "HWTRW_UID",
    "LLVL_UID",
}

_LIST_COLS = {"structure_colors"}
_BOOL_COLS = {"is_private"}


def _normalize_schema(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    geom_col = gdf.geometry.name
    for col in gdf.columns:
        if col == geom_col or col in _LIST_COLS or col in _BOOL_COLS:
            continue
        if col in _FLOAT_COLS:
            gdf[col] = pd.to_numeric(gdf[col], errors="coerce").astype("float64")
        elif col in _INT_COLS:
            gdf[col] = pd.to_numeric(gdf[col], errors="coerce").astype("Int64")
        else:
            # Prevents all-null string columns (e.g., NON_AID_TYPE, DAYMARK_COLOR)
            # from being written with Arrow type `null`
            gdf[col] = gdf[col].astype("string")
    return gdf


def convert(input_path: str, output_path: str, status_callback=print) -> None:
    input_path = input_path.replace("\\", "/")
    output_path = output_path.replace("\\", "/")
    filename = os.path.basename(input_path)

    status_callback(f"Reading Light List GeoJSON: {filename}...")
    gdf = gpd.read_file(input_path)

    if gdf.empty:
        status_callback(f"⚠️ Skipping empty Light List file: {filename}")
        return

    status_callback(f"Enriching {len(gdf)} Light List aids with synthetic columns...")
    gdf = enrich(gdf)
    gdf = _normalize_schema(gdf)

    if output_path.endswith(".parquet"):
        parquet_out = output_path
        os.makedirs(os.path.dirname(parquet_out), exist_ok=True)
    else:
        os.makedirs(output_path, exist_ok=True)
        parquet_out = os.path.join(output_path, "data.parquet").replace("\\", "/")

    status_callback(f"Writing GeoParquet: {parquet_out}")
    gdf.to_parquet(parquet_out, index=False, schema_version="1.0.0")

    status_callback(f"✨ Light List conversion complete ({len(gdf)} records)!")
