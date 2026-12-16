# converters/s-57/layers/bridge.py
import geopandas as gpd
import numpy as np
import pandas as pd
from ._s57_codes import CATBRG_MAP, extract_tokens, get_col

MIN_CLEARANCE_M = 15.24  # 50 feet in meters
OPENING_CATBRG = {"2", "3", "4", "5", "6", "7", "8"}


def _format_bridge_type(row: pd.Series) -> str:
    tokens = sorted(set(extract_tokens(row.get("CATBRG"))))
    base_label = (
        ", ".join(CATBRG_MAP.get(t, f"Bridge ({t})") for t in tokens)
        if tokens
        else "Bridge"
    )

    inform = row.get("INFORM")
    if pd.notna(inform) and str(inform).strip():
        return f"{base_label} ({str(inform).strip()})"
    return base_label


def enrich(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Adds `is_passable`, `pass_mode`, and `bridge_type` columns to the BRIDGE layer."""
    df = gdf.copy()

    cat_series = get_col(df, "CATBRG")
    is_opening = cat_series.apply(
        lambda v: bool(set(extract_tokens(v)) & OPENING_CATBRG)
    )

    verclr = pd.to_numeric(get_col(df, "VERCLR"), errors="coerce")
    verccl = pd.to_numeric(get_col(df, "VERCCL"), errors="coerce")
    vercop = pd.to_numeric(get_col(df, "VERCOP"), errors="coerce")

    pass_fixed = verclr.notna() & (verclr > MIN_CLEARANCE_M)
    pass_closed = is_opening & verccl.notna() & (verccl > MIN_CLEARANCE_M)
    pass_opening = (
        is_opening
        & ~pass_closed
        & (vercop.isna() | (vercop > MIN_CLEARANCE_M))
    )
    low_opening = (
        is_opening
        & ~pass_closed
        & vercop.notna()
        & (vercop <= MIN_CLEARANCE_M)
    )

    df["is_passable"] = pass_fixed | pass_closed | pass_opening
    df["pass_mode"] = np.select(
        [pass_fixed, pass_closed, pass_opening, low_opening],
        [
            "PASSABLE_FIXED",
            "PASSABLE_CLOSED",
            "PASSABLE_ON_OPENING",
            "IMPASSABLE_LOW_OPENING",
        ],
        default="IMPASSABLE",
    )
    df["bridge_type"] = df.apply(_format_bridge_type, axis=1)
    return df
