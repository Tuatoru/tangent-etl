# converters/s-57/layers/daymar.py
import geopandas as gpd
from ._s57_codes import (
    COLPAT_MAP,
    TOPSHP_MAP,
    get_col,
    translate_codes,
    translate_color_list,
)


def enrich(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Translates S-57 numeric codes on DAYMAR/TOPMAR into plain text columns."""
    df = gdf.copy()
    df["daymark_shape"] = translate_codes(get_col(df, "TOPSHP"), TOPSHP_MAP)
    df["daymark_colors"] = translate_color_list(get_col(df, "COLOUR"))
    df["daymark_pattern"] = translate_codes(get_col(df, "COLPAT"), COLPAT_MAP)
    return df
