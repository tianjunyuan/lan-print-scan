import base64
import contextlib
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import lan_print_scan as app


USB = "usb://Example/Example%20Mono%2042?serial=REDACTED"
IPP = "ipp://printer.local/ipp/print"
MODELS = "demo.ppd Example Mono 42, test driver\nother.ppd Another Printer\n"
SCAN = "device " + chr(96) + "test:0' is a Synthetic flatbed scanner\n"
PRIVATE = "_remote_any=0\n_remote_admin=0\n_share_printers=0\n"
PIXEL = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aIS8AAAAASUVORK5CYII=")


class Fake:
    def __init__(self, **out):
        self.out = {
            "lpinfo:v": f"direct {USB}\nnetwork {IPP}\n",
            "lpinfo:m": MODELS,
            "lpstat": "",
            "cupsctl": PRIVATE,
            "scanimage": SCAN,
        }
        self.out.update(out)
        self.calls = []

    def __call__(self, args, *, timeout=20, output=None):
        command, *flags = args
        self.calls.append((command, *flags))
        if command == "lpadmin" or "--share-printers" in flags:
            return ""
        if command == "scanimage" and output:
            output.write(PIXEL)
            return ""
        key = f"lpinfo:{flags[-1][1:]}" if command == "lpinfo" else command
        return self.out[key]


class TestPrinting(unittest.TestCase):
    def invoke(self, runner, *args):
        buf, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err):
            code = app.main(args, runner=runner)
        return code, buf.getvalue(), err.getvalue()

    def test_preview_never_mutates_and_hides_serial(self):
        engine = Fake()
        code, out, _ = self.invoke(engine, "setup", "--share-lan")
        self.assertEqual(code, 0)
        self.assertIn("driver=demo.ppd", out)
        self.assertNotIn("REDACTED", out)
        self.assertEqual([x[0] for x in engine.calls], ["lpinfo", "lpinfo"])

    def test_create_private_first_then_enable_sharing(self):
        engine = Fake()
        self.assertEqual(self.invoke(engine, "setup", "--apply", "--share-lan")[0], 0)
        self.assertIn("printer-is-shared=false", engine.calls[-3])
        self.assertEqual(engine.calls[-2], ("cupsctl", "-h", "localhost", "--share-printers"))
        self.assertIn("printer-is-shared=true", engine.calls[-1])

    def test_existing_same_queue_kept(self):
        engine = Fake(lpstat=f"device for lan-printer: {USB}\n")
        code, out, _ = self.invoke(engine, "setup", "--apply", "--share-lan")
        self.assertEqual(code, 0)
        self.assertIn("unchanged", out)
        self.assertFalse(any(c[0] in {"lpadmin", "cupsctl"} for c in engine.calls))

    def test_existing_case_insensitive_collision(self):
        engine = Fake(lpstat=f"device for LAN-PRINTER: {IPP}\n")
        self.assertEqual(self.invoke(engine, "setup", "--apply")[0], 2)
        self.assertFalse(any(c[0] == "lpadmin" for c in engine.calls))

    def test_different_queue_same_device_retained(self):
        engine = Fake(lpstat=f"device for existing: {USB}\n")
        self.assertEqual(self.invoke(engine, "setup", "--apply")[0], 2)
        self.assertFalse(any(c[0] == "lpadmin" for c in engine.calls))

    def test_multiple_usb_printers_require_selection(self):
        engine = Fake(**{"lpinfo:v": f"direct {USB}\ndirect usb://Other/Mono\n"})
        self.assertEqual(self.invoke(engine, "setup", "--apply")[0], 2)
        self.assertEqual(self.invoke(engine, "setup", "--printer", "3", "--apply")[0], 2)
        self.assertFalse(any(c[0] == "lpadmin" for c in engine.calls))

    def test_missing_driver_suggests_model_without_config(self):
        engine = Fake(**{"lpinfo:m": "other.ppd Another mono\n"})
        rc, _, err = self.invoke(engine, "setup", "--apply")
        self.assertEqual(rc, 2)
        self.assertIn("--model", err)
        self.assertFalse(any(c[0] == "lpadmin" for c in engine.calls))

    def test_ambiguous_driver_can_be_selected_explicitly(self):
        engine = Fake(**{"lpinfo:m": MODELS + "demo2.ppd Example Mono 42, second driver\n"})
        self.assertEqual(self.invoke(engine, "setup", "--apply")[0], 2)
        self.assertEqual(self.invoke(engine, "setup", "--model", "demo2.ppd", "--apply")[0], 0)
        self.assertIn("demo2.ppd", engine.calls[-1])

    def test_raw_and_unknown_driver_are_rejected(self):
        for bad in ("raw", "everywhere", "/tmp/uninstalled.ppd"):
            with self.subTest(bad=bad):
                self.assertEqual(self.invoke(Fake(), "setup", "--model", bad, "--apply")[0], 2)

    def test_explicit_ipp_uses_everywhere(self):
        engine = Fake()
        self.assertEqual(self.invoke(engine, "setup", "--ipp-uri", IPP, "--apply")[0], 0)
        self.assertIn("everywhere", engine.calls[-1])
        self.assertFalse(any(x[0] == "lpinfo" for x in engine.calls))

    def test_ipp_rejects_credentials_and_other_schemes(self):
        for bad in ("ipp://user:pw@printer.local/ipp/print", "file:///etc/passwd",
                    "ipp://printer.local", "ipp://printer.local:bad/ipp/print"):
            self.assertEqual(self.invoke(Fake(), "setup", "--ipp-uri", bad, "--apply")[0], 2)

    def test_unsafe_or_unverifiable_sharing_blocks_before_create(self):
        for policy in ("_remote_any=1\n_remote_admin=0\n_share_printers=0\n", ""):
            engine = Fake(cupsctl=policy)
            self.assertEqual(self.invoke(engine, "setup", "--share-lan", "--apply")[0], 2)
            self.assertFalse(any(x[0] == "lpadmin" for x in engine.calls))

    def test_unknown_queue_listing_fails_closed(self):
        engine = Fake(lpstat="unexpected scheduler output")
        self.assertEqual(self.invoke(engine, "setup", "--apply")[0], 2)
        self.assertFalse(any(x[0] == "lpadmin" for x in engine.calls))

    def test_scanner_required_preflight(self):
        engine = Fake(scanimage="")
        self.assertEqual(self.invoke(engine, "setup", "--apply", "--require-scanner")[0], 2)
        self.assertEqual(engine.calls, [("scanimage", "-L")])

    def test_sane_parser_excludes_camera(self):
        camera = "device " + chr(96) + "v4l:test' is a Synthetic webcam camera\n"
        devices = app.list_scanners(runner=Fake(scanimage=SCAN + camera))
        self.assertEqual([x.uri for x in devices], ["test:0"])

    def test_scan_publishes_only_once(self):
        with tempfile.TemporaryDirectory() as dirname:
            path = Path(dirname) / "page.png"
            engine = Fake()
            self.assertEqual(self.invoke(engine, "scan", "--output", str(path))[0], 0)
            value = path.read_bytes()
            self.assertTrue(value.startswith(app.PNG_HEADER))
            self.assertEqual(self.invoke(engine, "scan", "--output", str(path))[0], 2)
            self.assertEqual(path.read_bytes(), value)
            self.assertEqual(list(path.parent.iterdir()), [path])

    def test_scan_failure_does_not_publish_partial_file(self):
        def failing(args, *, output, **kwargs):
            output.write(b"partial")
            raise app.SetupError("synthetic failure")

        with tempfile.TemporaryDirectory() as dirname:
            path = Path(dirname) / "page.png"
            with self.assertRaises(app.SetupError):
                app.scan(app.Device("test:0", "fixture"), path, runner=failing)
            self.assertEqual(list(path.parent.iterdir()), [])

    def test_scan_invalid_bytes_are_not_published(self):
        def failing(args, *, output, **kwargs):
            output.write(PIXEL[:-12])
        with tempfile.TemporaryDirectory() as dirname:
            path = Path(dirname) / "page.png"
            with self.assertRaises(app.SetupError):
                app.scan(app.Device("test:0", "fixture"), path, runner=failing)
            self.assertEqual(list(path.parent.iterdir()), [])

    def test_cli_help_and_version(self):
        entry = Path(app.__file__)
        r = subprocess.run([sys.executable, str(entry), "--version"], capture_output=True, check=True)
        self.assertEqual(r.stdout.decode().strip(), app.VERSION)

    def test_command_executor_pins_cups_to_localhost(self):
        with patch.dict(os.environ, CUPS_SERVER="different.example", IPP_PORT="9999"):
            with patch("subprocess.run") as execute:
                execute.return_value = subprocess.CompletedProcess([], 0, b"", b"")
                app.cups("lpstat", "-v")
        self.assertEqual(execute.call_args.args[0], ["lpstat", "-h", "localhost", "-v"])
        self.assertEqual(execute.call_args.kwargs["env"]["CUPS_SERVER"], "localhost")
        self.assertEqual(execute.call_args.kwargs["env"]["IPP_PORT"], "631")


if __name__ == "__main__":
    unittest.main()
