import argparse
import os
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict

try:
    from .script import convert_layer_batch, load_sources_config
except ImportError:
    from converters.lnm.script import convert_layer_batch, load_sources_config


def download_sources(
    sources: dict[str, str], base_url: str, dest_dir: str, timeout_sec: float = 30.0
) -> None:
    if not base_url:
        raise ValueError(
            "Cannot use --download without --base-url or 'catalog_url'/'base_url' in lnm_sources.json"
        )
    os.makedirs(dest_dir, exist_ok=True)
    root = base_url.rstrip("/")

    for filename in sources:
        url = f"{root}/{urllib.parse.quote(filename)}"
        target = os.path.join(dest_dir, filename)
        print(f"Downloading {url} -> {target}")
        req = urllib.request.Request(url, headers={"User-Agent": "tangent-etl/1.0"})
        try:
            with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
                payload = resp.read()
            with open(target, "wb") as out:
                out.write(payload)
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                print(f"Skipping unavailable LNM file (HTTP 404): {filename}")
                continue
            raise


def run_batch(
    input_dir: str,
    output_root: str,
    config_path: str | None = None,
    download: bool = False,
    base_url_override: str | None = None,
) -> dict[str, int]:
    cfg = load_sources_config(config_path)
    sources: dict[str, str] = cfg.get("sources", {})
    base_url = base_url_override or cfg.get("base_url") or cfg.get("catalog_url", "")

    if download:
        download_sources(sources, base_url, input_dir)

    if not os.path.isdir(input_dir):
        print(f"LNM input directory does not exist: {input_dir}")
        return {}

    local_files = {
        entry.lower(): os.path.join(input_dir, entry)
        for entry in os.listdir(input_dir)
        if os.path.isfile(os.path.join(input_dir, entry))
    }

    by_layer: dict[str, list[str]] = defaultdict(list)
    for filename, layer in sources.items():
        candidate = os.path.join(input_dir, filename)
        if os.path.isfile(candidate):
            by_layer[layer].append(candidate)
        else:
            matched = local_files.get(filename.lower())
            if matched:
                by_layer[layer].append(matched)

    if not by_layer:
        print(f"No allowlisted LNM GeoJSON files found in {input_dir}")
        return {}

    counts: dict[str, int] = {}
    for layer, paths in sorted(by_layer.items()):
        out_parquet = os.path.join(output_root, "lnm", f"layer={layer}", "data.parquet")
        written = convert_layer_batch(paths, out_parquet)
        if written > 0:
            counts[layer] = written
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(description="Headless USCG MSI/LNM GeoJSON -> GeoParquet ETL")
    parser.add_argument("--input-dir", required=True, help="Directory holding LNM GeoJSON files")
    parser.add_argument("--output-root", default="data/output", help="Output root directory")
    parser.add_argument("--config", default=None, help="Optional path to lnm_sources.json")
    parser.add_argument("--download", action="store_true", help="Download allowlisted files first")
    parser.add_argument("--base-url", default=None, help="Base URL for --download")
    args = parser.parse_args()

    counts = run_batch(
        input_dir=args.input_dir,
        output_root=args.output_root,
        config_path=args.config,
        download=args.download,
        base_url_override=args.base_url,
    )
    print(f"LNM ETL complete: {counts}")


if __name__ == "__main__":
    main()