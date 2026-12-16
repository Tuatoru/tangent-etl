# converters/s-57/layers/__init__.py
import importlib
import geopandas as gpd

REGISTERED_LAYERS = {
    "BRIDGE": "bridge",
    "DAYMAR": "daymar",
    "TOPMAR": "daymar", 
    "LIGHTS": "lights",
    "BCNLAT": "bcnlat",
    "BCNISD": "bcnlat",
    "BCNSAW": "bcnlat",
    "BCNSPP": "bcnlat",
    "BCNCAR": "bcnlat",
    "BOYLAT": "boylat",
    "BOYISD": "boylat",
    "BOYSAW": "boylat",
    "BOYSPP": "boylat",
    "BOYCAR": "boylat",
    "WRECKS": "hazards",
    "OBSTRN": "hazards",
    "UWTROC": "hazards",
    "FOGSIG": "fogsig",
}


def apply_layer_enrichment(
    layer_name: str, gdf: gpd.GeoDataFrame
) -> gpd.GeoDataFrame:
    """Dynamically imports and invokes the registered layer submodule if present."""
    module_name = REGISTERED_LAYERS.get(layer_name.upper())
    if not module_name:
        return gdf

    module = importlib.import_module(f".{module_name}", package=__name__)
    return module.enrich(gdf)
