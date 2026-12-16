import os
import sys

os.environ["OGR_S57_OPTIONS"] = (
    "UPDATES=APPLY,RETURN_PRIMITIVES=OFF,RETURN_LINKAGES=ON,LNAM_REFS=ON"
)

import geopandas as gpd
import pyogrio

# Ensure local `layers` package resolves even when script.py is loaded by file path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from layers import apply_layer_enrichment


def convert(input_path, output_path, status_callback=print):
  output_path = output_path.replace("\\", "/")
  filename = os.path.basename(input_path)
  cell_id, _ = os.path.splitext(filename)

  status_callback(
      f"Extracting sub-layer signatures from chart cell ID: {cell_id}..."
  )

  layers = [name for name, _ in pyogrio.list_layers(input_path)]

  for layer_name in layers:
    try:
      gdf = gpd.read_file(input_path, layer=layer_name, LIST_AS_STRING="YES")
      if gdf.empty:
        continue

      gdf = apply_layer_enrichment(layer_name, gdf)

      output_dir = os.path.join(
          output_path, f"layer={layer_name.upper()}", f"cell={cell_id}"
      ).replace("\\", "/")
      os.makedirs(output_dir, exist_ok=True)

      layer_out = os.path.join(output_dir, "data.parquet").replace("\\", "/")
      status_callback(f"Writing structure: {layer_name} -> cell={cell_id}")
      gdf.to_parquet(layer_out, index=False, schema_version="1.0.0")

    except Exception as e:
      status_callback(f"⚠️ Skipped sub-layer feature [{layer_name}]: {e}")

  status_callback(f"✨ S-57 cell parsing operations complete for {cell_id}!")
