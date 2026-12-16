# converters/geojson/script.py
import geopandas as gpd
import os

def convert(input_path, output_path, status_callback=print):
    status_callback("Loading raw input GeoJSON data structure...")
    gdf = gpd.read_file(input_path)
    
    # Calculate path directories dynamically based on the path the GUI built
    output_dir = os.path.dirname(output_path)
    status_callback(f"Ensuring filesystem tree mapping exists: {output_dir}")
    os.makedirs(output_dir, exist_ok=True)
    
    status_callback(f"Writing native GeoParquet vector metadata payload to -> {output_path}")
    gdf.to_parquet(output_path, index=False, schema_version="1.0.0")
    status_callback("✨ GeoJSON dataset pipeline complete!")
