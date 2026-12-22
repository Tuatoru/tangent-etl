import os
import tempfile
from typing import Any, Callable
import urllib.request

import geopandas as gpd
import pandas as pd
import pyarrow as pa

try:
    from .parser import parse_ndbc_stations_xml
except ImportError:
    from converters.stations.parser import parse_ndbc_stations_xml

NDBC_STATIONS_URL = "https://www.ndbc.noaa.gov/activestations.xml"
DEFAULT_INPUT_DIR = "data/input/stations"
DEFAULT_STATIONS_FILENAME = "activestations.xml"
DEFAULT_TIMEOUT_SEC = 30.0
USER_AGENT = "tangent-etl/1.0"

SCHEMA_COLUMNS = [
    "station_id",
    "name",
    "owner",
    "pgm",
    "station_type",
    "lat",
    "lon",
    "elev_m",
    "has_met",
    "has_currents",
    "has_waterquality",
    "is_dart",
    "geometry",
]

_STR_COLS = ("station_id", "name", "owner", "pgm", "station_type")
_FLOAT_COLS = ("lat", "lon", "elev_m")
_BOOL_COLS = ("has_met", "has_currents", "has_waterquality", "is_dart")


def _string_series(values: list[str | None], index: pd.Index | None = None) -> pd.Series:
    if hasattr(pd, "ArrowDtype"):
        return pd.Series(values, index=index, dtype=pd.ArrowDtype(pa.string()))
    return pd.Series(values, index=index, dtype="string")


def download_stations(
    dest_path: str | None = None,
    url: str = NDBC_STATIONS_URL,
    input_dir: str = DEFAULT_INPUT_DIR,
    timeout_sec: float = DEFAULT_TIMEOUT_SEC,
    status_callback: Callable[[str], None] = print,
) -> str:
    """Downloads the NOAA NDBC active stations XML atomically to disk."""
    if dest_path:
        clean_dest = dest_path.replace("\\", "/")
        target_path = (
            clean_dest
            if clean_dest.lower().endswith(".xml")
            else os.path.join(clean_dest, DEFAULT_STATIONS_FILENAME).replace("\\", "/")
        )
    else:
        target_path = os.path.join(input_dir, DEFAULT_STATIONS_FILENAME).replace(
            "\\", "/"
        )

    target_dir = os.path.dirname(target_path) or "."
    os.makedirs(target_dir, exist_ok=True)

    status_callback(f"Downloading NDBC active stations XML: {url} -> {target_path}")
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})

    fd, tmp_path = tempfile.mkstemp(
        prefix=".ndbc_stations_", suffix=".xml.tmp", dir=target_dir
    )
    os.close(fd)
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            payload = resp.read()
        head = payload.lstrip()[:64].lower()
        if head.startswith(b"<!doctype html") or head.startswith(b"<html"):
            raise ValueError(
                f"Expected XML from {url}, but received HTML (check URL or network/captive portal)"
            )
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
            empty_data[col] = _string_series([])
        for col in _FLOAT_COLS:
            empty_data[col] = pd.Series(dtype="float64")
        for col in _BOOL_COLS:
            empty_data[col] = pd.Series(dtype="bool")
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

    for col in _BOOL_COLS:
        df[col] = pd.Series(
            [
                bool(v) if v is not None and not pd.isna(v) else False
                for v in df[col].tolist()
            ],
            index=df.index,
            dtype="bool",
        )

    df = df.sort_values(
        by=["station_id"],
        ascending=[True],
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
        else os.path.join(clean_out, "stations.parquet").replace("\\", "/")
    )
    target_dir = os.path.dirname(parquet_out) or "."
    os.makedirs(target_dir, exist_ok=True)

    status_callback(f"Writing NDBC Stations GeoParquet ({len(gdf)} rows): {parquet_out}")
    fd, tmp_path = tempfile.mkstemp(
        prefix=".stations_", suffix=".parquet.tmp", dir=target_dir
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


def convert(
    input_path: str,
    output_path: str | None = None,
    output_root: str = "data/output",
    status_callback: Callable[[str], None] = print,
) -> int:
    clean_in = input_path.replace("\\", "/")
    if not os.path.isfile(clean_in):
        raise FileNotFoundError(f"NDBC stations XML file does not exist: {input_path}")

    status_callback(
        f"Reading NDBC active stations XML: {os.path.basename(clean_in)}..."
    )
    records = parse_ndbc_stations_xml(clean_in)
    gdf = build_geodataframe(records)

    target_path = (
        output_path
        if output_path
        else os.path.join(output_root, "stations", "stations.parquet")
    )
    write_geoparquet(gdf, target_path, status_callback=status_callback)
    status_callback(f"NDBC stations conversion complete ({len(gdf)} stations).")
    return len(gdf)