import argparse

try:
    from .script import convert
except ImportError:
    from converters.coastpilot.script import convert


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Headless NOAA Coast Pilot XML/ZIP -> GeoParquet 1.0.0 ETL"
    )
    parser.add_argument(
        "--input",
        required=True,
        help="Path to a CPB*_WEB.zip archive or directory of CPB*_C*.xml files",
    )
    parser.add_argument(
        "--output-root",
        default="data/output",
        help="Output root directory (writes <output_root>/coastpilot/vol=<VOL>/data.parquet)",
    )
    args = parser.parse_args()

    counts = convert(input_path=args.input, output_root=args.output_root)
    print(f"Coast Pilot ETL complete: {counts}")


if __name__ == "__main__":
    main()