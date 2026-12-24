import argparse
import sys

try:
    from .script import (
        COOPS_CURRENT_STATIONS_URL,
        COOPS_TIDE_STATIONS_URL,
        DEFAULT_INPUT_DIR,
        convert,
        download_stations,
    )
except ImportError:
    from converters.stations.script import (
        COOPS_CURRENT_STATIONS_URL,
        COOPS_TIDE_STATIONS_URL,
        DEFAULT_INPUT_DIR,
        convert,
        download_stations,
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Headless NOAA CO-OPS Tide & Current Stations JSON -> GeoParquet 1.0.0 ETL"
    )
    parser.add_argument(
        "--input",
        default=None,
        help="Path to directory of CO-OPS station JSON files or a single stations JSON file",
    )
    parser.add_argument(
        "--tide-input",
        default=None,
        help="Path to local coops_tide_stations.json file",
    )
    parser.add_argument(
        "--current-input",
        default=None,
        help="Path to local coops_current_stations.json file",
    )
    parser.add_argument(
        "--download",
        action="store_true",
        help="Download NOAA CO-OPS tidepredictions & currentpredictions JSON before converting",
    )
    parser.add_argument(
        "--tide-url",
        default=COOPS_TIDE_STATIONS_URL,
        help="Override tidepredictions stations JSON URL when --download is set",
    )
    parser.add_argument(
        "--current-url",
        default=COOPS_CURRENT_STATIONS_URL,
        help="Override currentpredictions stations JSON URL when --download is set",
    )
    parser.add_argument(
        "--input-dir",
        default=DEFAULT_INPUT_DIR,
        help="Directory to store downloaded CO-OPS station JSON files when --download is set",
    )
    parser.add_argument(
        "--output-root",
        default="data/output",
        help="Output root directory (writes <output_root>/stations/coops_stations.parquet)",
    )
    args = parser.parse_args()

    if not args.input and not args.tide_input and not args.current_input and not args.download:
        parser.error("Either --input, --tide-input/--current-input, or --download must be specified.")

    tide_path = args.tide_input
    current_path = args.current_input
    try:
        if args.download:
            tide_path, current_path = download_stations(
                input_dir=args.input_dir,
                tide_url=args.tide_url,
                current_url=args.current_url,
            )

        count = convert(
            input_path=args.input,
            output_root=args.output_root,
            tide_path=tide_path,
            current_path=current_path,
        )
    except Exception as exc:
        print(f"CO-OPS Stations ETL failed: {exc}", file=sys.stderr)
        sys.exit(1)

    print(f"CO-OPS Stations ETL complete: {count} stations")


if __name__ == "__main__":
    main()