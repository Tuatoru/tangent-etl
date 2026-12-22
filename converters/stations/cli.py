import argparse
import os
import sys

try:
    from .script import (
        DEFAULT_INPUT_DIR,
        DEFAULT_STATIONS_FILENAME,
        NDBC_STATIONS_URL,
        convert,
        download_stations,
    )
except ImportError:
    from converters.stations.script import (
        DEFAULT_INPUT_DIR,
        DEFAULT_STATIONS_FILENAME,
        NDBC_STATIONS_URL,
        convert,
        download_stations,
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Headless NOAA NDBC Active Stations XML -> GeoParquet 1.0.0 ETL"
    )
    parser.add_argument(
        "--input",
        default=None,
        help="Path to local activestations.xml file",
    )
    parser.add_argument(
        "--download",
        action="store_true",
        help="Download activestations.xml before converting",
    )
    parser.add_argument(
        "--url",
        default=NDBC_STATIONS_URL,
        help="Override stations XML URL when --download is set",
    )
    parser.add_argument(
        "--input-dir",
        default=DEFAULT_INPUT_DIR,
        help="Directory to store downloaded activestations.xml when --download is set",
    )
    parser.add_argument(
        "--output-root",
        default="data/output",
        help="Output root directory (writes <output_root>/stations/stations.parquet)",
    )
    args = parser.parse_args()

    if not args.input and not args.download:
        parser.error("Either --input or --download must be specified.")

    xml_path = args.input
    try:
        if args.download:
            dest = (
                args.input
                if args.input
                else os.path.join(args.input_dir, DEFAULT_STATIONS_FILENAME)
            )
            xml_path = download_stations(
                dest_path=dest,
                url=args.url,
                input_dir=args.input_dir,
            )

        assert xml_path is not None
        count = convert(input_path=xml_path, output_root=args.output_root)
    except Exception as exc:
        print(f"NDBC Stations ETL failed: {exc}", file=sys.stderr)
        sys.exit(1)

    print(f"NDBC Stations ETL complete: {count} stations")


if __name__ == "__main__":
    main()