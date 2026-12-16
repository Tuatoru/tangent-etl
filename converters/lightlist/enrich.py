import geopandas as gpd
import pandas as pd
from ._ll_codes import (
    LL_AID_SUBTYPE_MAP,
    LL_SOUND_MAP,
    LL_DESCRIPTION_TYPE_MAP,
    parse_ll_colors,
    parse_ll_structure,
)


def _str_col(df: pd.DataFrame, col: str) -> pd.Series:
    """Safely extracts a column as a normalized uppercase string Series."""
    if col not in df.columns:
        return pd.Series("", index=df.index, dtype="string")
    return df[col].astype("string").fillna("").str.strip().str.upper()


def _resolve_aid_category(row: pd.Series) -> str:
    desc = str(row.get("DESCRIPTION_TYPE") or "").strip().upper()
    if desc in LL_DESCRIPTION_TYPE_MAP:
        return LL_DESCRIPTION_TYPE_MAP[desc]

    # Fallback if DESCRIPTION_TYPE is missing or an uncommon code
    name = str(row.get("NAME") or "").upper()
    if "RANGE" in name:
        return "Range"
    if str(row.get("AID_SUBTYPE") or "").upper() == "FL" or "BUOY" in name:
        return "Buoy"
    if "DAYBEACON" in name:
        return "Daybeacon"
    return "Unspecified"


def enrich(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Adds clean, pre-translated synthetic columns for the Rust Light List reader."""
    df = gdf.copy()

    df["aid_category"] = df.apply(_resolve_aid_category, axis=1).astype("string")

    df["support_kind"] = (
        _str_col(df, "AID_SUBTYPE")
        .map(LL_AID_SUBTYPE_MAP)
        .fillna("Unknown")
        .astype("string")
    )

    color_series = df["COLOR"] if "COLOR" in df.columns else pd.Series(None, index=df.index)
    df["structure_colors"] = color_series.apply(parse_ll_colors)

    df["structure_shape"] = (
        _str_col(df, "STRUCTURE_TYPE")
        .apply(parse_ll_structure)
        .astype("string")
    )

    df["sound_signal"] = (
        _str_col(df, "SOUND_EMITTER_TYPE")
        .map(lambda k: LL_SOUND_MAP.get(k, k if k and k != "N/A" else None))
        .astype("string")
    )

    df["is_private"] = (
        _str_col(df, "AID_TYPE").eq("PA")
        | _str_col(df, "REMARK").str.contains("PRIVATE AID", regex=False)
    ).astype("bool")

    return df
