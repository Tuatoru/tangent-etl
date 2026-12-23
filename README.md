# tangent-etl

Headless maritime data ingestion, enrichment, and GeoParquet `1.0.0` conversion pipeline for [`tangent`](https://github.com).

Converts NOAA Electronic Navigational Charts (S-57), the NOAA ENC Product Catalog (ISO 19115 XML), USCG Light Lists, USCG Local Notice to Mariners (MSI/LNM), NOAA Coast Pilot volumes, NDBC weather/wave station catalogs, Passage Planner route weather briefings, and Morning Brief marine/weather/tide/current feeds into Hive-partitioned GeoParquet `1.0.0` (`EPSG:4326`) datasets and offline JSON snapshots optimized for fast spatial pruning on a Raspberry Pi.

---

## Repository Structure

```text
tangent-etl/
└── converters/
    ├── brief/          # Open-Meteo weather/marine, NWS alerts, CWF & AFD (.MARINE), CO-OPS tides/currents (+ optional LNM)
    ├── coastpilot/     # NOAA US Coast Pilot XML/ZIP -> geocoded GeoParquet paragraphs (Volumes 1–10)
    ├── enccatalog/     # NOAA ENC Product Catalog (ISO 19115 XML) -> cell footprints & download URLs
    ├── lightlist/      # USCG Light List GeoJSON -> enriched ATON GeoParquet (Districts D01–D17)
    ├── lnm/            # USCG MSI/LNM GeoJSON -> approved & enriched navigational notice layers
    ├── planner_wx/     # Passage waypoint ETA weather/seas, live NDBC buoys & departure/arrival NWS .MARINE AFDs
    ├── s57/            # NOAA S-57 (.000 / .zip) -> enriched buoy, beacon, light, bridge & hazard layers
    └── stations/       # NOAA NDBC active meteorological/wave station catalog -> stations.parquet
```

---

## Setup

### Prerequisites
- Python 3.11+
- Geospatial Python stack (`geopandas`, `pyarrow`, `pyogrio`, `shapely`, `pandas`, `numpy`)

### Create Virtual Environment
```bash
python -m venv .venv
source .venv/bin/activate        # Linux / Raspberry Pi / macOS
# .venv\Scripts\Activate.ps1     # Windows PowerShell

pip install geopandas pyarrow pyogrio shapely pandas numpy
```

---

## Headless CLI Reference

Every converter is invoked via `python -m converters.<module>.cli` and supports both online fetching (`--download`) and offline local conversion.

### 1. NOAA ENC Product Catalog (`converters.enccatalog.cli`)
Downloads and parses `ENCProdCat_19115.xml` into `enc_catalog.parquet` so `tangent`'s Passage Planner can identify missing ENC cells and look up direct download URLs.

```bash
# Download latest NOAA ENC Product Catalog and convert to GeoParquet
python -m converters.enccatalog.cli --download --output-root data/output

# Convert a local XML file
python -m converters.enccatalog.cli --input data/input/enccatalog/ENCProdCat_19115.xml --output-root data/output
```

### 2. NOAA S-57 ENC Charts (`converters.s57.cli`)
Downloads `<CELL>.zip` archives (resolving URLs from `enc_catalog.parquet` when available), safely extracts `.000` base cells and `.001+` updates, translates S-57 attribute codes, and writes per-layer GeoParquet partitions.

```bash
# Download, extract, and convert specific NOAA ENC cells
python -m converters.s57.cli --cells US5RI1CC US4CN22M --download --output-root data/output

# Convert local .000 files or .zip archives in a directory
python -m converters.s57.cli --input data/input/enc --output-root data/output
```

### 3. USCG Light List (`converters.lightlist.cli`)
Downloads USCG Light List GeoJSON shards (`lightListD<NN>_<part>.geojson`) for one or more USCG districts (`1, 2, 5, 7, 8, 9, 11, 13, 14, 17`) and enriches aid categories, structure shapes, colors, and sound signals.

```bash
# Download and convert District 1 (New England) and District 5 (Mid-Atlantic)
python -m converters.lightlist.cli --districts 1 5 --download --output-root data/output

# Download all standard coastal/inland USCG districts
python -m converters.lightlist.cli --download --output-root data/output

# Convert local Light List GeoJSON files
python -m converters.lightlist.cli --input data/input/lightlist --output-root data/output
```

### 4. NOAA Coast Pilot (`converters.coastpilot.cli`)
Downloads NOAA Coast Pilot `CPB<VOL>_WEB.zip` archives (Volumes `1–10`), parses chapter XMLs, resolves `<CP_GEO_LOC>` coordinates and inherited section locations, and writes per-volume GeoParquet files.

```bash
# Download and convert Volume 2 (Cape Cod to Sandy Hook)
python -m converters.coastpilot.cli --volumes 2 --download --output-root data/output

# Download all 10 volumes
python -m converters.coastpilot.cli --download --output-root data/output

# Convert a local CPB2_WEB.zip or folder of CPB*_C*.xml files
python -m converters.coastpilot.cli --input data/input/coastpilot/CPB2_WEB.zip --output-root data/output
```

### 5. USCG Local Notice to Mariners (`converters.lnm.cli`)
Downloads allowlisted USCG MSI/LNM GeoJSON feeds configured in `converters/lnm/lnm_sources.json`, filters approved notices, extracts LLNRs, VHF channels, signal summaries, and effective windows, and writes grouped GeoParquet layers.

```bash
# Download and convert all allowlisted LNM layers
python -m converters.lnm.cli --input-dir data/input/lnm --output-root data/output --download

# Convert previously downloaded LNM GeoJSON files offline
python -m converters.lnm.cli --input-dir data/input/lnm --output-root data/output
```

### 6. Morning Brief & LNM Sync (`converters.brief.cli`)
Fetches Open-Meteo marine/atmospheric 12-hour forecasts, active NWS marine alerts, NWS Coastal Waters Forecast (`CWF`), NWS Area Forecast Discussion (`.MARINE` AFD), and nearest NOAA CO-OPS tidal current and MLLW tide-height predictions, writing `brief/morning_brief.json` atomically.

```bash
# Fetch Morning Brief + refresh LNM overlays for anchor coordinates
python -m converters.brief.cli --lat 41.3193 --lon -71.9888 --output-root data/output --with-lnm
```

### 7. NDBC Station Catalog (`converters.stations.cli`)
Downloads NOAA NDBC `activestations.xml` and writes active coastal/offshore weather and wave stations to `stations/stations.parquet` for offline corridor buoy discovery in Passage Planner.

```bash
python -m converters.stations.cli --download --output-root data/output
```

### 8. Passage Planner Weather & Route Briefing (`converters.planner_wx.cli`)
Fetches waypoint ETA weather/seas forecasts (`Open-Meteo`), `WIND_AGAINST_CURRENT` advisories, live NDBC buoy observations, and departure/arrival NWS `.MARINE` Area Forecast Discussions (`AFD`), writing `planner/route_wx.json` atomically.

```bash
python -m converters.planner_wx.cli --waypoints-json '[{"name":"Start","lat":41.3193,"lon":-71.9888,"eta_utc":"2026-12-23T12:00:00Z"}]' --output-root data/output
```

---

## Output Directory Layout (`--output-root`)

All converters write GeoParquet `1.0.0` (`EPSG:4326`) partitions and JSON snapshots into the exact layout read by `tangent`:

```text
data/output/
├── brief/
│   └── morning_brief.json
├── planner/
│   └── route_wx.json
├── enccatalog/
│   └── enc_catalog.parquet
├── stations/
│   └── stations.parquet
├── enc/s57/
│   └── layer=<LAYER>/cell=<CELL_ID>/data.parquet
├── lightlist/layer=LIGHTLIST/
│   └── district=D<NN>/part=<P>/data.parquet
├── lnm/
│   └── layer=<ATON_CHANGES|BRIDGES|HAZARDS|MARINE_EVENTS|OPERATIONS>/data.parquet
└── coastpilot/
    └── vol=<1..10>/data.parquet
```

---

## Testing

Run the full unit test suite across all converters (no live network access required):

```bash
python -m unittest discover -s converters
```
