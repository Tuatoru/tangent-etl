# converters/s-57/layers/hazards.py
import geopandas as gpd
import pandas as pd
from ._s57_codes import (
    CATOBS_MAP,
    CATWRK_MAP,
    EXPSOU_MAP,
    QUASOU_MAP,
    STATUS_MAP,
    TECSOU_MAP,
    WATLEV_MAP,
    get_col,
    translate_codes,
)


def enrich(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Translates S-57 numeric codes on WRECKS, OBSTRN, and UWTROC into plain text columns."""
    df = gdf.copy()

    df["water_level"] = translate_codes(get_col(df, "WATLEV"), WATLEV_MAP)
    if "CATWRK" in df.columns:
        df["wreck_category"] = translate_codes(df["CATWRK"], CATWRK_MAP)
    if "CATOBS" in df.columns:
        df["obstruction_category"] = translate_codes(df["CATOBS"], CATOBS_MAP)
    df["sounding_quality"] = translate_codes(get_col(df, "QUASOU"), QUASOU_MAP)
    df["sounding_technique"] = translate_codes(get_col(df, "TECSOU"), TECSOU_MAP)
    df["exposition_of_sounding"] = translate_codes(get_col(df, "EXPSOU"), EXPSOU_MAP)
    df["hazard_status"] = translate_codes(get_col(df, "STATUS"), STATUS_MAP)

    if "VALSOU" in df.columns:
        df["least_depth_m"] = pd.to_numeric(df["VALSOU"], errors="coerce")

    return df
