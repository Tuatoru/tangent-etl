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
    from converters.coastpilot.script import convert

DEFAULT_BASE_URL = "https://nauticalcharts.noaa.gov/publications/coast-pilot/files"
DEFAULT_INPUT_DIR = "data/input/coastpilot"
DEFAULT_OUTPUT_ROOT = "data/output"
DEFAULT_TIMEOUT_SEC = 60.0
VALID_VOLUMES = (1, 2, 3, 4, 5, 6, 7, 8, 9, 10)
USER_AGENT = "tangent-etl/1.0"

_VOLUME_INPUT_RE = re.compile(r"^(?:cpb|cp|vol=?)?(\d+)$", re.IGNORECASE)


def normalize_volume(raw: str | int) -> int:
    """Normalizes a Coast Pilot volume (1..10, 'cpb2', 'cp2', 'vol=2') into an int."""
    if isinstance(raw, bool):
        raise ValueError(f"Invalid Coast Pilot volume: {raw!r}")
    if isinstance(raw, int):
        if raw not in VALID_VOLUMES:
            raise ValueError(
                f"Invalid Coast Pilot volume: {raw!r}. Expected 1 through 10."
            )
        return raw
    if not isinstance(raw, str):
        raise ValueError(f"Invalid Coast Pilot volume: {raw!r}")

    match = _VOLUME_INPUT_RE.fullmatch(raw.strip())
    if not match:
        raise ValueError(
            f"Invalid Coast Pilot volume: {raw!r}. Expected 1..10 or a code like 'CPB2'."
        )
    volume = int(match.group(1))
    if volume not in VALID_VOLUMES:
        raise ValueError(
            f"Invalid Coast Pilot volume: {raw!r}. Expected 1 through 10."
        )
    return volume


def download_coastpilot_zip(
    volume: int | str,
    input_dir: str = DEFAULT_INPUT_DIR,
    base_url: str = DEFAULT_BASE_URL,
    timeout_sec: float = DEFAULT_TIMEOUT_SEC,
    status_callback: Callable[[str], None] = print,
) -> str:
    """Downloads a NOAA Coast Pilot CPB<VOL>_WEB.zip archive atomically into input_dir."""
    vol = normalize_volume(volume)
    os.makedirs(input_dir, exist_ok=True)

    filename = f"CPB{vol}_WEB.zip"
    url = f"{base_url.rstrip('/')}/cp{vol}/{urllib.parse.quote(filename)}"
    target_path = os.path.join(input_dir, filename)

    status_callback(f"Downloading Coast Pilot volume {vol}: {url} -> {target_path}")
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})

    fd, tmp_path = tempfile.mkstemp(
        prefix=f".CPB{vol}_WEB_", suffix=".zip.tmp", dir=input_dir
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


def _find_local_volume_zip(vol: int, search_path: str) -> str:
    expected_name = f"CPB{vol}_WEB.zip"
    if os.path.isfile(search_path):
        if os.path.basename(search_path).upper() == expected_name:
            return search_path
        raise FileNotFoundError(
            f"Local Coast Pilot archive {expected_name} not found at {search_path}"
        )

    candidate = os.path.join(search_path, expected_name)
    if os.path.isfile(candidate):
        return candidate

    if os.path.isdir(search_path):
        for entry in sorted(os.listdir(search_path)):
            full = os.path.join(search_path, entry)
            if os.path.isfile(full) and entry.upper() == expected_name:
                return full

    raise FileNotFoundError(
        f"Local Coast Pilot archive {expected_name} not found in {search_path}"
    )


def _install_volumes_with_report(
    volumes: list[str | int],
    input_dir: str = DEFAULT_INPUT_DIR,
    output_root: str = DEFAULT_OUTPUT_ROOT,
    download: bool = True,
    base_url: str = DEFAULT_BASE_URL,
    source_dir: str | None = None,
    status_callback: Callable[[str], None] = print,
) -> tuple[dict[int, int], dict[int, str]]:
    normalized_vols = [normalize_volume(v) for v in volumes]
    lookup_dir = source_dir or input_dir

    counts: dict[int, int] = {}
    errors: dict[int, str] = {}

    for vol in normalized_vols:
        try:
            if download:
                zip_path = download_coastpilot_zip(
                    volume=vol,
                    input_dir=input_dir,
                    base_url=base_url,
                    status_callback=status_callback,
                )
            else:
                zip_path = _find_local_volume_zip(vol, lookup_dir)

            vol_counts = convert(
                input_path=zip_path,
                output_root=output_root,
                status_callback=status_callback,
            )
            counts.update(vol_counts)
        except Exception as exc:
            errors[vol] = str(exc)

    return counts, errors


def install_volumes(
    volumes: list[str | int],
    input_dir: str = DEFAULT_INPUT_DIR,
    output_root: str = DEFAULT_OUTPUT_ROOT,
    download: bool = True,
    base_url: str = DEFAULT_BASE_URL,
    status_callback: Callable[[str], None] = print,
) -> dict[int, int]:
    """Downloads (optional) and converts Coast Pilot volumes into GeoParquet."""
    counts, errors = _install_volumes_with_report(
        volumes=volumes,
        input_dir=input_dir,
        output_root=output_root,
        download=download,
        base_url=base_url,
        status_callback=status_callback,
    )
    if errors:
        summary = "; ".join(f"vol {vol}: {msg}" for vol, msg in errors.items())
        raise RuntimeError(f"Failed to install Coast Pilot volume(s): {summary}")
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Headless NOAA Coast Pilot XML/ZIP -> GeoParquet 1.0.0 ETL"
    )
    parser.add_argument(
        "--input",
        default=None,
        help="Path to a CPB*_WEB.zip archive or directory of CPB*_C*.xml files",
    )
    parser.add_argument(
        "--volumes",
        nargs="+",
        default=None,
        help="One or more Coast Pilot volume numbers/codes (1..10, e.g. 1 2 or CPB2)",
    )
    parser.add_argument(
        "--download",
        action="store_true",
        help="Download CPB<VOL>_WEB.zip for --volumes (or all volumes 1..10) into --input-dir",
    )
    parser.add_argument(
        "--base-url",
        default=DEFAULT_BASE_URL,
        help="Base URL for Coast Pilot zip downloads",
    )
    parser.add_argument(
        "--input-dir",
        default=DEFAULT_INPUT_DIR,
        help="Directory to cache downloaded CPB<VOL>_WEB.zip archives",
    )
    parser.add_argument(
        "--output-root",
        default=DEFAULT_OUTPUT_ROOT,
        help="Output root directory (writes <output_root>/coastpilot/vol=<VOL>/data.parquet)",
    )
    args = parser.parse_args()

    if not args.input and not args.volumes and not args.download:
        parser.error(
            "At least one of --input, --volumes, or --download must be specified."
        )

    if args.volumes or args.download:
        if args.volumes:
            try:
                volumes = [normalize_volume(v) for v in args.volumes]
            except ValueError as exc:
                parser.error(str(exc))
        else:
            volumes = list(VALID_VOLUMES)

        counts, errors = _install_volumes_with_report(
            volumes=volumes,
            input_dir=args.input_dir,
            output_root=args.output_root,
            download=args.download,
            base_url=args.base_url,
            source_dir=args.input,
        )
        if counts:
            print(f"Coast Pilot ETL complete: {counts}")
        if errors:
            for vol, msg in errors.items():
                print(
                    f"Coast Pilot ETL failed for volume {vol}: {msg}",
                    file=sys.stderr,
                )
            sys.exit(1)
        return

    assert args.input is not None
    try:
        counts = convert(input_path=args.input, output_root=args.output_root)
    except Exception as exc:
        print(f"Coast Pilot ETL failed: {exc}", file=sys.stderr)
        sys.exit(1)

    print(f"Coast Pilot ETL complete: {counts}")


if __name__ == "__main__":
    main()