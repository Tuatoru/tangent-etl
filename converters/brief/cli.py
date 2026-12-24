import argparse
from datetime import datetime, timezone
import json
import os
import tempfile
from typing import Any

try:
    from ..lnm.cli import run_batch as run_lnm_batch
    from .currents import fetch_currents, fetch_tides
    from .weather import (
        fetch_coastal_forecast,
        fetch_marine,
        fetch_marine_discussion,
        fetch_nws_alerts,
        fetch_weather,
    )
except ImportError:
    from converters.brief.currents import fetch_currents, fetch_tides
    from converters.brief.weather import (
        fetch_coastal_forecast,
        fetch_marine,
        fetch_marine_discussion,
        fetch_nws_alerts,
        fetch_weather,
    )
    from converters.lnm.cli import run_batch as run_lnm_batch


def write_morning_brief_atomic(payload: dict[str, Any], output_root: str) -> str:
    brief_dir = os.path.join(output_root, "brief")
    os.makedirs(brief_dir, exist_ok=True)
    target_path = os.path.join(brief_dir, "morning_brief.json")

    fd, tmp_path = tempfile.mkstemp(
        prefix=".morning_brief_", suffix=".tmp", dir=brief_dir
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump(payload, out, indent=2)
            out.write("\n")
        os.replace(tmp_path, target_path)
    except Exception:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise
    return target_path


def build_morning_brief(
    lat: float,
    lon: float,
    output_root: str = "data/output",
    with_lnm: bool = False,
    lnm_input_dir: str = "data/input/lnm",
) -> dict[str, Any]:
    source_status: dict[str, str] = {}
    source_errors: dict[str, str] = {}

    weather: dict[str, Any] | None = None
    try:
        weather = fetch_weather(lat, lon)
        source_status["weather"] = "ok"
    except Exception as exc:
        source_status["weather"] = "error"
        source_errors["weather"] = str(exc)

    marine: dict[str, Any] | None = None
    try:
        marine = fetch_marine(lat, lon)
        source_status["marine"] = "ok"
    except Exception as exc:
        source_status["marine"] = "error"
        source_errors["marine"] = str(exc)

    alerts: list[dict[str, Any]] = []
    try:
        alerts = fetch_nws_alerts(lat, lon)
        source_status["alerts"] = "ok"
    except Exception as exc:
        source_status["alerts"] = "error"
        source_errors["alerts"] = str(exc)

    coastal_forecast: dict[str, Any] | None = None
    try:
        coastal_forecast, coastal_status = fetch_coastal_forecast(lat, lon)
        source_status["coastal_forecast"] = coastal_status
    except Exception as exc:
        coastal_forecast = None
        source_status["coastal_forecast"] = "error"
        source_errors["coastal_forecast"] = str(exc)

    marine_discussion: dict[str, Any] | None = None
    try:
        marine_discussion, afd_status = fetch_marine_discussion(lat, lon)
        source_status["marine_discussion"] = afd_status
    except Exception as exc:
        marine_discussion = None
        source_status["marine_discussion"] = "error"
        source_errors["marine_discussion"] = str(exc)

    currents: dict[str, Any] | None = None
    try:
        currents, currents_status = fetch_currents(lat, lon, output_root=output_root)
        source_status["currents"] = currents_status
    except Exception as exc:
        currents = None
        source_status["currents"] = "error"
        source_errors["currents"] = str(exc)

    tides: dict[str, Any] | None = None
    try:
        tides, tides_status = fetch_tides(lat, lon, output_root=output_root)
        source_status["tides"] = tides_status
    except Exception as exc:
        tides = None
        source_status["tides"] = "error"
        source_errors["tides"] = str(exc)

    lnm_sync: dict[str, Any] | None = None
    if with_lnm:
        try:
            counts = run_lnm_batch(
                input_dir=lnm_input_dir,
                output_root=output_root,
                download=True,
            )
            source_status["lnm"] = "ok"
            lnm_sync = {"status": "ok", "layers": counts}
        except Exception as exc:
            source_status["lnm"] = "error"
            source_errors["lnm"] = str(exc)
            lnm_sync = {"status": "error", "layers": {}}

    brief: dict[str, Any] = {
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "location": {"lat": lat, "lon": lon},
        "weather": weather,
        "marine": marine,
        "alerts": alerts,
        "coastal_forecast": coastal_forecast,
        "marine_discussion": marine_discussion,
        "currents": currents,
        "tides": tides,
        "lnm_sync": lnm_sync,
        "source_status": source_status,
        "source_errors": source_errors,
    }
    return brief


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Headless Morning Brief fetcher -> offline morning_brief.json"
    )
    parser.add_argument("--lat", type=float, required=True, help="Latitude in decimal degrees")
    parser.add_argument("--lon", type=float, required=True, help="Longitude in decimal degrees")
    parser.add_argument("--output-root", default="data/output", help="Output root directory")
    parser.add_argument(
        "--with-lnm",
        action="store_true",
        help="Also download and convert USCG LNM GeoJSON layers into GeoParquet",
    )
    parser.add_argument(
        "--lnm-input-dir",
        default="data/input/lnm",
        help="Directory for downloaded LNM GeoJSON files when --with-lnm is set",
    )
    args = parser.parse_args()

    brief = build_morning_brief(
        lat=args.lat,
        lon=args.lon,
        output_root=args.output_root,
        with_lnm=args.with_lnm,
        lnm_input_dir=args.lnm_input_dir,
    )
    out_path = write_morning_brief_atomic(brief, args.output_root)
    print(f"Morning brief written: {out_path}")


if __name__ == "__main__":
    main()