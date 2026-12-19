import argparse
import os

try:
    from .script import (
        DEFAULT_CATALOG_FILENAME,
        DEFAULT_INPUT_DIR,
        ENC_CATALOG_URL,
        convert,
        download_catalog,
    )
except ImportError:
    from converters.enccatalog.script import (
        DEFAULT_CATALOG_FILENAME,
        DEFAULT_INPUT_DIR,
        ENC_CATALOG_URL,
        convert,
        download_catalog,
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Headless NOAA ENC Product Catalog (ISO 19115 XML) -> GeoParquet 1.0.0 ETL"
    )
    parser.add_argument(
        "--input",
        default=None,
        help="Path to local ENCProdCat_19115.xml file",
    )
    parser.add_argument(
        "--download",
        action="store_true",
        help="Download ENCProdCat_19115.xml from NOAA before converting",
    )
    parser.add_argument(
        "--url",
        default=ENC_CATALOG_URL,
        help="Override catalog XML URL when --download is set",
    )
    parser.add_argument(
        "--input-dir",
        default=DEFAULT_INPUT_DIR,
        help="Directory to store downloaded ENCProdCat_19115.xml when --download is set",
    )
    parser.add_argument(
        "--output-root",
        default="data/output",
        help="Output root directory (writes <output_root>/enccatalog/enc_catalog.parquet)",
    )
    args = parser.parse_args()

    if not args.input and not args.download:
        parser.error("Either --input or --download must be specified.")

    xml_path = args.input
    if args.download:
        dest = (
            args.input
            if args.input
            else os.path.join(args.input_dir, DEFAULT_CATALOG_FILENAME)
        )
        xml_path = download_catalog(
            dest_path=dest,
            url=args.url,
            input_dir=args.input_dir,
        )

    assert xml_path is not None
    count = convert(input_path=xml_path, output_root=args.output_root)
    print(f"ENC Catalog ETL complete: {count} cells")


if __name__ == "__main__":
    main()