import json
import os
import tempfile
from typing import Any, Callable
import urllib.request

import geopandas as gpd
import pandas as pd
import pyarrow as pa

try:
    from .parser import deduplicate_station_records, parse_coops_stations_json
except ImportError:
    from converters.stations.parser import (
        deduplicate_station_records,
        parse_coops_stations_json,
    )

COOPS_TIDE_STATIONS_URL = (
    "https://api.tidesandcurrents.noaa.gov/mdapi/prod/webapi/stations.json"
    "?type=tidepredictions"
)
COOPS_CURRENT_STATIONS_URL = (
    "https://api.tidesandcurrents.noaa.gov/mdapi/prod/webapi/stations.json"
    "?type=currentpredictions"
)

DEFAULT_INPUT_DIR = "data/input/stations"
DEFAULT_TIDE_FILENAME = "coops_tide_stations.json"
DEFAULT_CURRENT_FILENAME = "coops_current_stations.json"
DEFAULT_PARQUET_FILENAME = "coops_stations.parquet"
DEFAULT_TIMEOUT_SEC = 30.0
USER_AGENT = "tangent-etl/1.0"

SCHEMA_COLUMNS = [
    "station_id",
    "name",
    "state",
    "station_kind",
    "station_type",
    "lat",
    "lon",
    "geometry",
]

_STR_COLS = ("station_id", "name", "state", "station_kind", "station_type")
_FLOAT_COLS = ("lat", "lon")


def _string_series(values: list[str | None], index: pd.Index | None = None) -> pd.Series:
    if hasattr(pd, "ArrowDtype"):
        return pd.Series(values, index=index, dtype=pd.ArrowDtype(pa.string()))
    return pd.Series(values, index=index, dtype="string")


def _download_json_atomic(
    url: str,
    target_path: str,
    timeout_sec: float,
    status_callback: Callable[[str], None],
    label: str,
) -> str:
    target_dir = os.path.dirname(target_path) or "."
    os.makedirs(target_dir, exist_ok=True)

    status_callback(f"Downloading NOAA CO-OPS {label} stations: {url} -> {target_path}")
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})

    fd, tmp_path = tempfile.mkstemp(
        prefix=f".coops_{label}_", suffix=".json.tmp", dir=target_dir
    )
    os.close(fd)
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            payload = resp.read()
        head = payload.lstrip()[:64].lower()
        if head.startswith(b"<!doctype html") or head.startswith(b"<html"):
            raise ValueError(
                f"Expected JSON from {url}, but received HTML (check URL or network/captive portal)"
            )
        parsed = json.loads(payload.decode("utf-8"))
        if not isinstance(parsed, dict) or not isinstance(parsed.get("stations"), list):
            raise ValueError(f"Unexpected CO-OPS stations JSON structure from {url}")
        with open(tmp_path, "wb") as out:
            out.write(payload)
        os.replace(tmp_path, target_path)
    except Exception:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise

    return target_path


def download_stations(
    input_dir: str = DEFAULT_INPUT_DIR,
    tide_url: str = COOPS_TIDE_STATIONS_URL,
    current_url: str = COOPS_CURRENT_STATIONS_URL,
    timeout_sec: float = DEFAULT_TIMEOUT_SEC,
    status_callback: Callable[[str], None] = print,
) -> tuple[str, str]:
    """Downloads NOAA CO-OPS tide & current prediction station catalogs atomically."""
    clean_dir = input_dir.replace("\\", "/")
    tide_target = os.path.join(clean_dir, DEFAULT_TIDE_FILENAME).replace("\\", "/")
    current_target = os.path.join(clean_dir, DEFAULT_CURRENT_FILENAME).replace("\\", "/")

    tide_path = _download_json_atomic(
        tide_url, tide_target, timeout_sec, status_callback, "tide"
    )
    current_path = _download_json_atomic(
        current_url, current_target, timeout_sec, status_callback, "current"
    )
    return tide_path, current_path


def build_geodataframe(records: list[dict[str, Any]]) -> gpd.GeoDataFrame:
    if not records:
        empty_data: dict[str, Any] = {}
        for col in _STR_COLS:
            empty_data[col] = _string_series([])
        for col in _FLOAT_COLS:
            empty_data[col] = pd.Series(dtype="float64")
        empty_data["geometry"] = gpd.GeoSeries([], crs="EPSG:4326")
        return gpd.GeoDataFrame(empty_data, geometry="geometry", crs="EPSG:4326")

    df = pd.DataFrame(records)
    for col in SCHEMA_COLUMNS:
        if col not in df.columns:
            df[col] = None
    df = df[SCHEMA_COLUMNS].copy()

    for col in _STR_COLS:
        cleaned = [None if pd.isna(v) else str(v) for v in df[col].tolist()]
        df[col] = _string_series(cleaned, index=df.index)

    for col in _FLOAT_COLS:
        df[col] = pd.to_numeric(df[col], errors="coerce").astype("float64")

    df = df.sort_values(
        by=["station_kind", "station_id"],
        ascending=[True, True],
        na_position="last",
    ).reset_index(drop=True)

    df["geometry"] = gpd.GeoSeries(df["geometry"].tolist(), index=df.index, crs="EPSG:4326")
    return gpd.GeoDataFrame(df, geometry="geometry", crs="EPSG:4326")


def write_geoparquet(
    gdf: gpd.GeoDataFrame,
    output_path: str,
    status_callback: Callable[[str], None] = print,
) -> str:
    clean_out = output_path.replace("\\", "/")
    parquet_out = (
        clean_out
        if clean_out.endswith(".parquet")
        else os.path.join(clean_out, DEFAULT_PARQUET_FILENAME).replace("\\", "/")
    )
    target_dir = os.path.dirname(parquet_out) or "."
    os.makedirs(target_dir, exist_ok=True)

    status_callback(f"Writing CO-OPS Stations GeoParquet ({len(gdf)} rows): {parquet_out}")
    fd, tmp_path = tempfile.mkstemp(
        prefix=".coops_stations_", suffix=".parquet.tmp", dir=target_dir
    )
    os.close(fd)
    try:
        gdf.to_parquet(tmp_path, index=False, schema_version="1.0.0")
        os.replace(tmp_path, parquet_out)
    except Exception:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise

    return parquet_out


def _resolve_input_sources(
    input_path: str | None,
    tide_path: str | None,
    current_path: str | None,
) -> list[tuple[str, str]]:
    sources: list[tuple[str, str]] = []
    if tide_path:
        sources.append((tide_path.replace("\\", "/"), "tide"))
    if current_path:
        sources.append((current_path.replace("\\", "/"), "current"))
    if sources:
        for path, _ in sources:
            if not os.path.isfile(path):
                raise FileNotFoundError(f"CO-OPS stations JSON file does not exist: {path}")
        return sources

    if not input_path:
        raise FileNotFoundError("No CO-OPS stations input path provided")

    clean_in = input_path.replace("\\", "/")
    if os.path.isdir(clean_in):
        tide_candidate = os.path.join(clean_in, DEFAULT_TIDE_FILENAME).replace("\\", "/")
        curr_candidate = os.path.join(clean_in, DEFAULT_CURRENT_FILENAME).replace("\\", "/")
        if os.path.isfile(tide_candidate):
            sources.append((tide_candidate, "tide"))
        if os.path.isfile(curr_candidate):
            sources.append((curr_candidate, "current"))
        if not sources:
            raise FileNotFoundError(
                f"No {DEFAULT_TIDE_FILENAME} or {DEFAULT_CURRENT_FILENAME} found in {input_path}"
            )
        return sources

    if os.path.isfile(clean_in):
        kind = "current" if "current" in os.path.basename(clean_in).lower() else "tide"
        return [(clean_in, kind)]

    raise FileNotFoundError(f"CO-OPS stations input path does not exist: {input_path}")


def convert(
    input_path: str | None = None,
    output_path: str | None = None,
    output_root: str = "data/output",
    tide_path: str | None = None,
    current_path: str | None = None,
    status_callback: Callable[[str], None] = print,
) -> int:
    sources = _resolve_input_sources(input_path, tide_path, current_path)

    all_records: list[dict[str, Any]] = []
    for json_path, kind in sources:
        status_callback(
            f"Reading NOAA CO-OPS {kind} stations JSON: {os.path.basename(json_path)}..."
        )
        all_records.extend(parse_coops_stations_json(json_path, kind))

    records = deduplicate_station_records(all_records)
    gdf = build_geodataframe(records)

    target_path = (
        output_path
        if output_path
        else os.path.join(output_root, "stations", DEFAULT_PARQUET_FILENAME)
    )
    write_geoparquet(gdf, target_path, status_callback=status_callback)
    status_callback(f"CO-OPS stations conversion complete ({len(gdf)} stations).")
    return len(gdf)