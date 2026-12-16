import geopandas as gpd
from ._s57_codes import CATFOG_MAP, STATUS_MAP, get_col, translate_codes


def enrich(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Translates S-57 numeric codes on FOGSIG into plain text columns."""
    df = gdf.copy()
    df["sound_signal"] = translate_codes(get_col(df, "CATFOG"), CATFOG_MAP)
    df["sound_status"] = translate_codes(get_col(df, "STATUS"), STATUS_MAP)
    return df
