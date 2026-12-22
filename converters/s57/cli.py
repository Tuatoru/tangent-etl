import argparse
import os
import re
import shutil
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from typing import Callable

try:
    from .script import convert
except ImportError:
    from converters.s57.script import convert

DEFAULT_BASE_URL = "https://charts.noaa.gov/ENCs"
DEFAULT_INPUT_DIR = "data/input/enc"
DEFAULT_OUTPUT_ROOT = "data/output"
DEFAULT_TIMEOUT_SEC = 60.0
USER_AGENT = "tangent-etl/1.0"

_CELL_ID_RE = re.compile(r"^[A-Z0-9]{8}$")


def validate_cell_id(cell_id: str) -> str:
    """Validates and normalizes an 8-character NOAA ENC cell identifier."""
    if not isinstance(cell_id, str):
        raise ValueError(f"Invalid ENC cell ID: {cell_id!r}")
    normalized = cell_id.strip().upper()
    if not _CELL_ID_RE.fullmatch(normalized):
        raise ValueError(
            f"Invalid ENC cell ID: {cell_id!r}. Expected 8 alphanumeric characters (^[A-Z0-9]{{8}}$)."
        )
    return normalized


def _lookup_catalog_urls(output_root: str) -> dict[str, str]:
    catalog_path = os.path.join(output_root, "enccatalog", "enc_catalog.parquet")
    if not os.path.isfile(catalog_path):
        return {}
    try:
        import pyarrow.parquet as pq

        table = pq.read_table(catalog_path, columns=["cell_name", "download_url"])
        urls: dict[str, str] = {}
        for cell_name, url in zip(
            table.column("cell_name").to_pylist(),
            table.column("download_url").to_pylist(),
        ):
            if cell_name and url:
                urls[str(cell_name).strip().upper()] = str(url).strip()
        return urls
    except Exception:
        return {}


def download_enc_zip(
    cell_id: str,
    input_dir: str = DEFAULT_INPUT_DIR,
    base_url: str = DEFAULT_BASE_URL,
    download_url: str | None = None,
    timeout_sec: float = DEFAULT_TIMEOUT_SEC,
    status_callback: Callable[[str], None] = print,
) -> str:
    """Downloads a NOAA S-57 ENC cell archive atomically into input_dir."""
    cell = validate_cell_id(cell_id)
    os.makedirs(input_dir, exist_ok=True)

    url = (
        download_url.strip()
        if download_url and download_url.strip()
        else f"{base_url.rstrip('/')}/{urllib.parse.quote(cell)}.zip"
    )
    target_path = os.path.join(input_dir, f"{cell}.zip")

    status_callback(f"Downloading ENC cell {cell}: {url} -> {target_path}")
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})

    fd, tmp_path = tempfile.mkstemp(
        prefix=f".{cell}_", suffix=".zip.tmp", dir=input_dir
    )
    os.close(fd)
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            with open(tmp_path, "wb") as out:
                shutil.copyfileobj(resp, out)
        os.replace(tmp_path, target_path)
    except Exception:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise

    return target_path


def _safe_member_path(abs_extract_dir: str, member_name: str) -> str:
    norm = member_name.replace("\\", "/")
    if norm.startswith("/") or (len(norm) >= 2 and norm[1] == ":"):
        raise ValueError(f"Unsafe absolute zip entry path: {member_name!r}")
    parts = [part for part in norm.split("/") if part not in ("", ".")]
    if ".." in parts:
        raise ValueError(f"Unsafe zip entry path (Zip Slip detected): {member_name!r}")
    target = os.path.abspath(os.path.join(abs_extract_dir, *parts))
    if os.path.commonpath([abs_extract_dir, target]) != abs_extract_dir:
        raise ValueError(f"Unsafe zip entry path outside target dir: {member_name!r}")
    return target


def extract_enc_zip(
    zip_path: str,
    extract_dir: str,
    status_callback: Callable[[str], None] = print,
) -> str:
    """Safely extracts a NOAA S-57 zip archive and returns the primary .000 file path."""
    if not os.path.isfile(zip_path):
        raise FileNotFoundError(f"ENC zip archive does not exist: {zip_path}")

    abs_extract_dir = os.path.abspath(extract_dir)
    os.makedirs(abs_extract_dir, exist_ok=True)
    status_callback(f"Extracting {os.path.basename(zip_path)} -> {abs_extract_dir}")

    s57_candidates: list[str] = []
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            if info.filename.startswith("__MACOSX/"):
                continue
            target_path = _safe_member_path(abs_extract_dir, info.filename)
            if info.is_dir() or info.filename.endswith(("/", "\\")):
                os.makedirs(target_path, exist_ok=True)
                continue

            os.makedirs(os.path.dirname(target_path), exist_ok=True)
            with zf.open(info, "r") as src, open(target_path, "wb") as dst:
                shutil.copyfileobj(src, dst)

            if target_path.lower().endswith(".000"):
                s57_candidates.append(target_path)

    if not s57_candidates:
        raise FileNotFoundError(f"No S-57 .000 base cell found in {zip_path}")

    s57_candidates.sort()
    zip_stem = os.path.splitext(os.path.basename(zip_path))[0].upper()
    for candidate in s57_candidates:
        if os.path.splitext(os.path.basename(candidate))[0].upper() == zip_stem:
            return candidate
    return s57_candidates[0]


def _find_local_cell_source(cell: str, search_dir: str) -> tuple[str, str]:
    zip_candidate = os.path.join(search_dir, f"{cell}.zip")
    if os.path.isfile(zip_candidate):
        return "zip", zip_candidate

    target_name = f"{cell}.000".lower()
    if os.path.isdir(search_dir):
        for root_dir, _, files in os.walk(search_dir):
            for entry in sorted(files):
                low = entry.lower()
                if low == target_name:
                    return "s57", os.path.join(root_dir, entry)
                if low == f"{cell}.zip".lower():
                    return "zip", os.path.join(root_dir, entry)

    raise FileNotFoundError(
        f"Local ENC cell {cell} (.zip or .000) not found in {search_dir}"
    )


def _install_cells_with_report(
    cell_ids: list[str],
    input_dir: str = DEFAULT_INPUT_DIR,
    output_root: str = DEFAULT_OUTPUT_ROOT,
    download: bool = True,
    base_url: str = DEFAULT_BASE_URL,
    keep_zip: bool = True,
    source_dir: str | None = None,
    status_callback: Callable[[str], None] = print,
) -> tuple[dict[str, str], dict[str, str]]:
    enc_out = os.path.join(output_root, "enc", "s57")
    catalog_urls = _lookup_catalog_urls(output_root) if download else {}
    lookup_dir = source_dir or input_dir

    succeeded: dict[str, str] = {}
    errors: dict[str, str] = {}

    for raw_cell in cell_ids:
        cell = validate_cell_id(raw_cell)
        try:
            downloaded_zip: str | None = None
            if download:
                downloaded_zip = download_enc_zip(
                    cell_id=cell,
                    input_dir=input_dir,
                    base_url=base_url,
                    download_url=catalog_urls.get(cell),
                    status_callback=status_callback,
                )
                s57_path = extract_enc_zip(
                    zip_path=downloaded_zip,
                    extract_dir=os.path.join(input_dir, cell),
                    status_callback=status_callback,
                )
            else:
                kind, found_path = _find_local_cell_source(cell, lookup_dir)
                if kind == "zip":
                    s57_path = extract_enc_zip(
                        zip_path=found_path,
                        extract_dir=os.path.join(input_dir, cell),
                        status_callback=status_callback,
                    )
                else:
                    s57_path = found_path

            convert(s57_path, enc_out, status_callback=status_callback)
            if downloaded_zip and not keep_zip and os.path.exists(downloaded_zip):
                os.unlink(downloaded_zip)
            succeeded[cell] = s57_path
        except Exception as exc:
            errors[cell] = str(exc)

    return succeeded, errors


def install_cells(
    cell_ids: list[str],
    input_dir: str = DEFAULT_INPUT_DIR,
    output_root: str = DEFAULT_OUTPUT_ROOT,
    download: bool = True,
    base_url: str = DEFAULT_BASE_URL,
    keep_zip: bool = True,
    status_callback: Callable[[str], None] = print,
) -> dict[str, str]:
    """Downloads (optional), extracts, and converts ENC cells into GeoParquet."""
    succeeded, errors = _install_cells_with_report(
        cell_ids=cell_ids,
        input_dir=input_dir,
        output_root=output_root,
        download=download,
        base_url=base_url,
        keep_zip=keep_zip,
        status_callback=status_callback,
    )
    if errors:
        summary = "; ".join(f"{cell}: {msg}" for cell, msg in errors.items())
        raise RuntimeError(f"Failed to install ENC cell(s): {summary}")
    return succeeded


def _convert_local_input(
    input_path: str,
    input_dir: str,
    output_root: str,
    status_callback: Callable[[str], None] = print,
) -> dict[str, str]:
    enc_out = os.path.join(output_root, "enc", "s57")
    if os.path.isfile(input_path):
        if input_path.lower().endswith(".zip"):
            stem = os.path.splitext(os.path.basename(input_path))[0].upper()
            s57_path = extract_enc_zip(
                input_path, os.path.join(input_dir, stem), status_callback=status_callback
            )
        else:
            s57_path = input_path
        convert(s57_path, enc_out, status_callback=status_callback)
        cell_key = os.path.splitext(os.path.basename(s57_path))[0].upper()
        return {cell_key: s57_path}

    if not os.path.isdir(input_path):
        raise FileNotFoundError(f"S-57 input path does not exist: {input_path}")

    s57_files: list[str] = []
    zip_files: list[str] = []
    for root_dir, _, files in os.walk(input_path):
        for entry in sorted(files):
            full = os.path.join(root_dir, entry)
            if entry.lower().endswith(".000"):
                s57_files.append(full)
            elif entry.lower().endswith(".zip"):
                zip_files.append(full)

    if not s57_files and not zip_files:
        raise FileNotFoundError(f"No .000 or .zip ENC files found in {input_path}")

    converted: dict[str, str] = {}
    for s57_path in sorted(s57_files):
        convert(s57_path, enc_out, status_callback=status_callback)
        key = os.path.splitext(os.path.basename(s57_path))[0].upper()
        converted[key] = s57_path
    for zip_path in sorted(zip_files):
        stem = os.path.splitext(os.path.basename(zip_path))[0].upper()
        if stem in converted:
            continue
        s57_path = extract_enc_zip(
            zip_path, os.path.join(input_dir, stem), status_callback=status_callback
        )
        convert(s57_path, enc_out, status_callback=status_callback)
        converted[stem] = s57_path
    return converted


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Headless NOAA S-57 ENC downloader/extractor -> GeoParquet 1.0.0 ETL"
    )
    parser.add_argument(
        "--cells",
        nargs="+",
        default=None,
        help="One or more 8-character NOAA ENC cell IDs (e.g. US5RI1CC US5RI1CD)",
    )
    parser.add_argument(
        "--input",
        default=None,
        help="Local .000 file, .zip archive, or directory containing ENC files",
    )
    parser.add_argument(
        "--download",
        action="store_true",
        help="Download <CELL>.zip for each cell in --cells into --input-dir",
    )
    parser.add_argument(
        "--base-url",
        default=DEFAULT_BASE_URL,
        help="Fallback base URL for ENC cell zip downloads",
    )
    parser.add_argument(
        "--input-dir",
        default=DEFAULT_INPUT_DIR,
        help="Directory to cache downloaded ENC .zip archives and extracted cells",
    )
    parser.add_argument(
        "--output-root",
        default=DEFAULT_OUTPUT_ROOT,
        help="Output root directory (writes GeoParquet layers under <output_root>/enc/s57)",
    )
    parser.add_argument(
        "--keep-zip",
        action="store_true",
        default=True,
        help="Keep downloaded .zip archives in --input-dir as raw input cache (default: True)",
    )
    args = parser.parse_args()

    if not args.cells and not args.input:
        parser.error("At least one of --cells or --input must be specified.")

    if args.cells:
        try:
            cells = [validate_cell_id(c) for c in args.cells]
        except ValueError as exc:
            parser.error(str(exc))

        succeeded, errors = _install_cells_with_report(
            cell_ids=cells,
            input_dir=args.input_dir,
            output_root=args.output_root,
            download=args.download,
            base_url=args.base_url,
            keep_zip=args.keep_zip,
            source_dir=args.input,
        )
        if succeeded:
            print(f"S-57 ETL succeeded ({len(succeeded)}): {', '.join(succeeded)}")
        if errors:
            for cell, msg in errors.items():
                print(f"S-57 ETL failed for {cell}: {msg}", file=sys.stderr)
            sys.exit(1)
        return

    assert args.input is not None
    try:
        converted = _convert_local_input(
            input_path=args.input,
            input_dir=args.input_dir,
            output_root=args.output_root,
        )
    except Exception as exc:
        print(f"S-57 ETL failed: {exc}", file=sys.stderr)
        sys.exit(1)

    print(f"S-57 ETL complete ({len(converted)}): {', '.join(converted)}")


if __name__ == "__main__":
    main()