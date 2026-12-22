import io
import os
import sys
import tempfile
import unittest
import urllib.error
import zipfile
from unittest.mock import patch

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from converters.s57.cli import (
    download_enc_zip,
    extract_enc_zip,
    install_cells,
    main as cli_main,
    validate_cell_id,
)


def _build_enc_zip_bytes(cell_id: str, extra_entries: dict[str, bytes] | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(f"ENC_ROOT/{cell_id}/{cell_id}.000", b"S57-BASE-CELL")
        zf.writestr(f"ENC_ROOT/{cell_id}/{cell_id}.001", b"S57-UPDATE-1")
        zf.writestr("ENC_ROOT/README.TXT", b"NOAA ENC README")
        if extra_entries:
            for name, payload in extra_entries.items():
                zf.writestr(name, payload)
    return buf.getvalue()


class S57CliTests(unittest.TestCase):
    def test_validate_cell_id_normalizes_and_rejects_invalid_inputs(self):
        self.assertEqual(validate_cell_id("us5ri1cc"), "US5RI1CC")
        self.assertEqual(validate_cell_id("  US5RI1CD \n"), "US5RI1CD")

        for bad in ("../evil", "US5RI1CC.zip", "", "   ", "US5RI1C", "US5RI1CC9", "US5RI1C!"):
            with self.assertRaises(ValueError):
                validate_cell_id(bad)

    def test_download_extract_zip_slip_protection_and_install_cells(self):
        zip_bytes = _build_enc_zip_bytes("US5RI1CC")
        seen_urls = []
        seen_headers = {}

        def fake_urlopen(req, timeout=60.0):
            seen_urls.append(req.full_url)
            seen_headers.update({k.lower(): v for k, v in req.header_items()})
            return io.BytesIO(zip_bytes)

        with tempfile.TemporaryDirectory() as tmp:
            in_dir = os.path.join(tmp, "input", "enc")
            out_root = os.path.join(tmp, "output")

            with (
                patch("converters.s57.cli.urllib.request.urlopen", side_effect=fake_urlopen),
                patch("converters.s57.cli.convert") as mock_convert,
            ):
                succeeded = install_cells(
                    ["us5ri1cc"],
                    input_dir=in_dir,
                    output_root=out_root,
                    download=True,
                    status_callback=lambda _: None,
                )

            self.assertEqual(seen_urls, ["https://charts.noaa.gov/ENCs/US5RI1CC.zip"])
            self.assertEqual(seen_headers.get("user-agent"), "tangent-etl/1.0")

            cached_zip = os.path.join(in_dir, "US5RI1CC.zip")
            self.assertTrue(os.path.isfile(cached_zip))

            expected_s57 = os.path.abspath(
                os.path.join(in_dir, "US5RI1CC", "ENC_ROOT", "US5RI1CC", "US5RI1CC.000")
            )
            expected_update = os.path.abspath(
                os.path.join(in_dir, "US5RI1CC", "ENC_ROOT", "US5RI1CC", "US5RI1CC.001")
            )
            expected_out = os.path.join(out_root, "enc", "s57")

            self.assertEqual(succeeded, {"US5RI1CC": expected_s57})
            self.assertTrue(os.path.isfile(expected_s57))
            self.assertTrue(os.path.isfile(expected_update))
            mock_convert.assert_called_once()
            call_args, call_kwargs = mock_convert.call_args
            self.assertEqual(call_args[0], expected_s57)
            self.assertEqual(call_args[1], expected_out)
            self.assertIn("status_callback", call_kwargs)

            # Verify Zip Slip traversal is blocked and does not write outside extract_dir
            evil_zip = os.path.join(tmp, "evil.zip")
            evil_extract = os.path.join(tmp, "safe_extract", "US5RI1CC")
            outside_target = os.path.abspath(os.path.join(tmp, "evil.txt"))
            with open(evil_zip, "wb") as f:
                f.write(_build_enc_zip_bytes("US5RI1CC", {"../../evil.txt": b"pwned"}))

            with self.assertRaises(ValueError):
                extract_enc_zip(evil_zip, evil_extract, status_callback=lambda _: None)
            self.assertFalse(os.path.exists(outside_target))

    def test_cli_main_end_to_end_multi_cell_download(self):
        payloads = {
            "https://charts.noaa.gov/ENCs/US5RI1CC.zip": _build_enc_zip_bytes("US5RI1CC"),
            "https://charts.noaa.gov/ENCs/US5RI1CD.zip": _build_enc_zip_bytes("US5RI1CD"),
        }

        def fake_urlopen(req, timeout=60.0):
            return io.BytesIO(payloads[req.full_url])

        with tempfile.TemporaryDirectory() as tmp:
            in_dir = os.path.join(tmp, "in")
            out_root = os.path.join(tmp, "out")
            argv = [
                "cli.py",
                "--cells",
                "US5RI1CC",
                "US5RI1CD",
                "--download",
                "--input-dir",
                in_dir,
                "--output-root",
                out_root,
            ]

            with (
                patch.object(sys, "argv", argv),
                patch("converters.s57.cli.urllib.request.urlopen", side_effect=fake_urlopen),
                patch("converters.s57.cli.convert") as mock_convert,
            ):
                cli_main()

            expected_out = os.path.join(out_root, "enc", "s57")
            self.assertEqual(mock_convert.call_count, 2)
            converted_inputs = [call.args[0] for call in mock_convert.call_args_list]
            converted_outputs = [call.args[1] for call in mock_convert.call_args_list]
            self.assertEqual(
                converted_inputs,
                [
                    os.path.abspath(os.path.join(in_dir, "US5RI1CC", "ENC_ROOT", "US5RI1CC", "US5RI1CC.000")),
                    os.path.abspath(os.path.join(in_dir, "US5RI1CD", "ENC_ROOT", "US5RI1CD", "US5RI1CD.000")),
                ],
            )
            self.assertEqual(converted_outputs, [expected_out, expected_out])

    def test_uses_enc_catalog_download_url_and_isolates_batch_failures(self):
        with tempfile.TemporaryDirectory() as tmp:
            in_dir = os.path.join(tmp, "in")
            out_root = os.path.join(tmp, "out")
            catalog_dir = os.path.join(out_root, "enccatalog")
            os.makedirs(catalog_dir, exist_ok=True)

            catalog_table = pa.table(
                {
                    "cell_name": ["US5RI1CC"],
                    "download_url": ["https://charts.noaa.gov/custom/US5RI1CC.zip"],
                }
            )
            pq.write_table(catalog_table, os.path.join(catalog_dir, "enc_catalog.parquet"))

            seen_urls = []

            def fake_urlopen(req, timeout=60.0):
                seen_urls.append(req.full_url)
                if "US5RI1CD" in req.full_url:
                    raise urllib.error.HTTPError(
                        req.full_url, 404, "Not Found", hdrs=None, fp=None
                    )
                return io.BytesIO(_build_enc_zip_bytes("US5RI1CC"))

            argv = [
                "cli.py",
                "--cells",
                "US5RI1CC",
                "US5RI1CD",
                "--download",
                "--input-dir",
                in_dir,
                "--output-root",
                out_root,
            ]
            stderr_buf = io.StringIO()
            with (
                patch.object(sys, "argv", argv),
                patch("converters.s57.cli.urllib.request.urlopen", side_effect=fake_urlopen),
                patch("converters.s57.cli.convert") as mock_convert,
                patch("sys.stderr", stderr_buf),
            ):
                with self.assertRaises(SystemExit) as exit_ctx:
                    cli_main()

            self.assertEqual(exit_ctx.exception.code, 1)
            self.assertEqual(
                seen_urls,
                [
                    "https://charts.noaa.gov/custom/US5RI1CC.zip",
                    "https://charts.noaa.gov/ENCs/US5RI1CD.zip",
                ],
            )
            self.assertEqual(mock_convert.call_count, 1)
            self.assertIn("US5RI1CD", stderr_buf.getvalue())

    def test_offline_cells_require_local_source_and_download_cleans_temp_on_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            in_dir = os.path.join(tmp, "in")
            out_root = os.path.join(tmp, "out")
            os.makedirs(in_dir, exist_ok=True)

            with self.assertRaises(RuntimeError):
                install_cells(
                    ["US5RI1CC"],
                    input_dir=in_dir,
                    output_root=out_root,
                    download=False,
                    status_callback=lambda _: None,
                )

            with patch(
                "converters.s57.cli.urllib.request.urlopen",
                side_effect=urllib.error.URLError("offline"),
            ):
                with self.assertRaises(urllib.error.URLError):
                    download_enc_zip(
                        "US5RI1CC", input_dir=in_dir, status_callback=lambda _: None
                    )
            self.assertEqual(os.listdir(in_dir), [])


if __name__ == "__main__":
    unittest.main()