import json
import os
import re
import geopandas as gpd
import pandas as pd

try:
    from .enrich import enrich, normalize_schema
except ImportError:
    from converters.lnm.enrich import enrich, normalize_schema

DEFAULT_CONFIG_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "lnm_sources.json"
)


def load_sources_config(config_path: str | None = None) -> dict:
    path = config_path or DEFAULT_CONFIG_PATH
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def resolve_target_layer(filename: str, config: dict | None = None) -> str:
    cfg = config if config is not None else load_sources_config()
    base = os.path.basename(filename)
    sources = cfg.get("sources", {})
    if base in sources:
        return sources[base]
    lower_sources = {k.lower(): v for k, v in sources.items()}
    if base.lower() in lower_sources:
        return lower_sources[base.lower()]
    stem = os.path.splitext(base)[0]
    return re.sub(r"[_\s]+\d+$", "", stem).upper()


def read_and_enrich(input_path: str, status_callback=print) -> gpd.GeoDataFrame:
    clean_in = input_path.replace("\\", "/")
    filename = os.path.basename(clean_in)
    status_callback(f"Reading LNM GeoJSON: {filename}...")
    gdf = gpd.read_file(clean_in)
    if gdf.empty:
        return normalize_schema(gdf)
    enriched = enrich(gdf)
    status_callback(f"Approved LNM notices in {filename}: {len(enriched)}/{len(gdf)}")
    return enriched


def _write_geoparquet(gdf: gpd.GeoDataFrame, output_path: str, status_callback=print) -> str:
    clean_out = output_path.replace("\\", "/")
    parquet_out = (
        clean_out
        if clean_out.endswith(".parquet")
        else os.path.join(clean_out, "data.parquet").replace("\\", "/")
    )
    os.makedirs(os.path.dirname(parquet_out), exist_ok=True)
    status_callback(f"Writing LNM GeoParquet ({len(gdf)} rows): {parquet_out}")
    gdf.to_parquet(parquet_out, index=False, schema_version="1.0.0")
    return parquet_out


def convert(input_path: str, output_path: str, status_callback=print) -> None:
    gdf = read_and_enrich(input_path, status_callback=status_callback)
    if gdf.empty:
        status_callback(f"⚠️ Skipping empty/unapproved LNM file: {os.path.basename(input_path)}")
        return
    _write_geoparquet(gdf, output_path, status_callback=status_callback)
    status_callback("✨ LNM GeoParquet conversion complete!")


def convert_layer_batch(
    input_paths: list[str], output_path: str, status_callback=print
) -> int:
    frames = []
    for path in input_paths:
        gdf = read_and_enrich(path, status_callback=status_callback)
        if not gdf.empty:
            frames.append(gdf)

    if not frames:
        status_callback(f"⚠️ No approved rows for target {output_path}; skipping.")
        return 0

    combined = (
        frames[0]
        if len(frames) == 1
        else gpd.GeoDataFrame(pd.concat(frames, ignore_index=True), geometry="geometry", crs="EPSG:4326")
    )
    combined = normalize_schema(combined)
    _write_geoparquet(combined, output_path, status_callback=status_callback)
    return len(combined)