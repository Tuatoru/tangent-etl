import argparse
import os
import re
import shutil
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from typing import Callable

try:
    from .script import convert
except ImportError:
    from converters.lightlist.script import convert

DEFAULT_BASE_URL = "https://navcen.uscg.gov/sites/default/files/msi"
DEFAULT_INPUT_DIR = "data/input/lightlist"
DEFAULT_OUTPUT_ROOT = "data/output"
DEFAULT_TIMEOUT_SEC = 30.0
DEFAULT_DISTRICTS = (1, 2, 5, 7, 8, 9, 11, 13, 14, 17)
USER_AGENT = "tangent-etl/1.0"

_DISTRICT_INPUT_RE = re.compile(r"^(?:D)?(\d+)$", re.IGNORECASE)
_DISTRICT_FILE_RE = re.compile(r"(?:lightListD|District\s+)(\d+)_(\d+)", re.IGNORECASE)
_GEOJSON_EXTS = (".geojson", ".json")


def normalize_district(raw: str | int) -> int:
    """Normalizes a USCG district code (e.g. 1, '1', 'D01') into a positive integer."""
    if isinstance(raw, bool):
        raise ValueError(f"Invalid USCG district: {raw!r}")
    if isinstance(raw, int):
        if raw <= 0:
            raise ValueError(f"Invalid USCG district: {raw!r}")
        return raw
    if not isinstance(raw, str):
        raise ValueError(f"Invalid USCG district: {raw!r}")

    match = _DISTRICT_INPUT_RE.fullmatch(raw.strip())
    if not match:
        raise ValueError(
            f"Invalid USCG district: {raw!r}. Expected a positive number or 'D<NN>' code."
        )
    district = int(match.group(1))
    if district <= 0:
        raise ValueError(f"Invalid USCG district: {raw!r}")
    return district


def resolve_output_path(
    input_path: str, output_root: str = DEFAULT_OUTPUT_ROOT
) -> str:
    """Resolves the Rust-compatible Light List GeoParquet partition path."""
    filename = os.path.basename(input_path)
    stem, _ = os.path.splitext(filename)
    match = _DISTRICT_FILE_RE.search(stem)

    if match:
        dist_code = f"D{int(match.group(1)):02d}"
        part_num = match.group(2)
        return os.path.join(
            output_root,
            "lightlist",
            "layer=LIGHTLIST",
            f"district={dist_code}",
            f"part={part_num}",
            "data.parquet",
        ).replace("\\", "/")

    return os.path.join(
        output_root,
        "lightlist",
        "layer=LIGHTLIST",
        f"file={stem}",
        "data.parquet",
    ).replace("\\", "/")


def _is_geojson_file(path: str) -> bool:
    return path.lower().endswith(_GEOJSON_EXTS)


def _extract_district_from_filename(path: str) -> int | None:
    stem, _ = os.path.splitext(os.path.basename(path))
    match = _DISTRICT_FILE_RE.search(stem)
    return int(match.group(1)) if match else None


def download_district_lightlist(
    district: int | str,
    input_dir: str = DEFAULT_INPUT_DIR,
    base_url: str = DEFAULT_BASE_URL,
    timeout_sec: float = DEFAULT_TIMEOUT_SEC,
    status_callback: Callable[[str], None] = print,
) -> list[str]:
    """Downloads USCG Light List GeoJSON shard(s) for a district atomically."""
    dist_num = normalize_district(district)
    os.makedirs(input_dir, exist_ok=True)
    root = base_url.rstrip("/")
    downloaded: list[str] = []

    part = 1
    while True:
        filename = f"lightListD{dist_num:02d}_{part}.geojson"
        url = f"{root}/{urllib.parse.quote(filename)}"
        target_path = os.path.join(input_dir, filename)

        status_callback(f"Downloading {url} -> {target_path}")
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})

        fd, tmp_path = tempfile.mkstemp(
            prefix=f".lightListD{dist_num:02d}_{part}_",
            suffix=".geojson.tmp",
            dir=input_dir,
        )
        os.close(fd)
        try:
            with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
                with open(tmp_path, "wb") as out:
                    shutil.copyfileobj(resp, out)
            os.replace(tmp_path, target_path)
            downloaded.append(target_path)
        except urllib.error.HTTPError as exc:
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)
            if exc.code == 404 and part > 1:
                status_callback(
                    f"No additional Light List shard (HTTP 404): {filename}"
                )
                break
            raise
        except Exception:
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)
            raise

        part += 1

    return downloaded


def _collect_local_files(
    search_path: str, target_districts: set[int] | None
) -> list[str]:
    if os.path.isfile(search_path):
        if not _is_geojson_file(search_path):
            raise ValueError(
                f"Expected .geojson or .json input file, got: {search_path}"
            )
        return [search_path]

    if not os.path.isdir(search_path):
        raise FileNotFoundError(
            f"Light List input path does not exist: {search_path}"
        )

    matched: list[str] = []
    for root_dir, _, files in os.walk(search_path):
        for entry in sorted(files):
            if not _is_geojson_file(entry):
                continue
            full_path = os.path.join(root_dir, entry)
            if target_districts is not None:
                file_dist = _extract_district_from_filename(full_path)
                if file_dist not in target_districts:
                    continue
            matched.append(full_path)

    return sorted(matched)


def run_batch(
    input_path: str | None = None,
    districts: list[str | int] | None = None,
    input_dir: str = DEFAULT_INPUT_DIR,
    output_root: str = DEFAULT_OUTPUT_ROOT,
    download: bool = False,
    base_url: str = DEFAULT_BASE_URL,
    status_callback: Callable[[str], None] = print,
) -> dict[str, str]:
    """Downloads (optional) and converts Light List GeoJSON files into GeoParquet."""
    norm_districts: list[int] | None = (
        [normalize_district(d) for d in districts]
        if districts is not None
        else None
    )
    target_set: set[int] | None = (
        set(norm_districts) if norm_districts is not None else None
    )

    candidate_files: list[str] = []
    seen_abs: set[str] = set()

    def _add_file(path: str) -> None:
        abs_path = os.path.abspath(path)
        if abs_path not in seen_abs:
            seen_abs.add(abs_path)
            candidate_files.append(path)

    if download:
        dl_districts = (
            norm_districts
            if norm_districts is not None
            else list(DEFAULT_DISTRICTS)
        )
        for dist in dl_districts:
            for path in download_district_lightlist(
                district=dist,
                input_dir=input_dir,
                base_url=base_url,
                status_callback=status_callback,
            ):
                _add_file(path)

    if input_path is not None:
        for path in _collect_local_files(input_path, target_set):
            _add_file(path)
    elif not download and target_set is not None:
        if os.path.isdir(input_dir):
            for path in _collect_local_files(input_dir, target_set):
                _add_file(path)

    if not candidate_files:
        return {}

    converted: dict[str, str] = {}
    for src_path in candidate_files:
        out_parquet = resolve_output_path(src_path, output_root=output_root)
        convert(src_path, out_parquet, status_callback=status_callback)
        converted[src_path] = out_parquet
    return converted


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Headless USCG Light List GeoJSON -> GeoParquet 1.0.0 ETL"
    )
    parser.add_argument(
        "--input",
        default=None,
        help="Path to a Light List .geojson/.json file or directory of GeoJSON files",
    )
    parser.add_argument(
        "--districts",
        nargs="+",
        default=None,
        help="USCG district numbers or codes to download/filter (e.g. 1 5 or D01 D05)",
    )
    parser.add_argument(
        "--download",
        action="store_true",
        help="Download USCG Light List GeoJSON files into --input-dir",
    )
    parser.add_argument(
        "--base-url",
        default=DEFAULT_BASE_URL,
        help="Base URL for --download",
    )
    parser.add_argument(
        "--input-dir",
        default=DEFAULT_INPUT_DIR,
        help="Directory for downloaded or local district Light List GeoJSON files",
    )
    parser.add_argument(
        "--output-root",
        default=DEFAULT_OUTPUT_ROOT,
        help="Output root directory (writes <output_root>/lightlist/layer=LIGHTLIST/...)",
    )
    args = parser.parse_args()

    if not args.input and not args.download and not args.districts:
        parser.error(
            "At least one of --input, --download, or --districts must be specified."
        )

    if args.districts:
        try:
            for d in args.districts:
                normalize_district(d)
        except ValueError as exc:
            parser.error(str(exc))

    try:
        converted = run_batch(
            input_path=args.input,
            districts=args.districts,
            input_dir=args.input_dir,
            output_root=args.output_root,
            download=args.download,
            base_url=args.base_url,
        )
    except Exception as exc:
        print(f"Light List ETL failed: {exc}", file=sys.stderr)
        sys.exit(1)

    if not converted:
        print(
            "Light List ETL failed: no matching Light List GeoJSON files found.",
            file=sys.stderr,
        )
        sys.exit(1)

    print(
        f"Light List ETL complete ({len(converted)}): {', '.join(converted.values())}"
    )


if __name__ == "__main__":
    main()