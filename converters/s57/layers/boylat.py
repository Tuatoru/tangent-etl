# converters/s-57/layers/boylat.py
import geopandas as gpd
from ._s57_codes import (
    BOYSHP_MAP,
    CATCAM_MAP,
    CATLAM_MAP,
    CATSPM_MAP,
    COLPAT_MAP,
    NATCON_MAP,
    STATUS_MAP,
    get_col,
    translate_codes,
    translate_color_list,
)


def enrich(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Translates S-57 numeric codes on buoy layers into plain text columns."""
    df = gdf.copy()
    df["buoy_shape"] = translate_codes(get_col(df, "BOYSHP"), BOYSHP_MAP)
    df["lateral_category"] = translate_codes(get_col(df, "CATLAM"), CATLAM_MAP)
    if "CATCAM" in df.columns:
        df["cardinal_category"] = translate_codes(df["CATCAM"], CATCAM_MAP)
    if "CATSPM" in df.columns:
        df["special_purpose_category"] = translate_codes(df["CATSPM"], CATSPM_MAP)
    df["buoy_colors"] = translate_color_list(get_col(df, "COLOUR"))
    df["buoy_pattern"] = translate_codes(get_col(df, "COLPAT"), COLPAT_MAP)
    df["buoy_material"] = translate_codes(get_col(df, "NATCON"), NATCON_MAP)
    df["buoy_status"] = translate_codes(get_col(df, "STATUS"), STATUS_MAP)
    return df
