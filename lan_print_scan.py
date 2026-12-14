#!/usr/bin/env python3
"""Set up a CUPS print queue and discover/capture a page with SANE."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from urllib.parse import unquote, urlsplit

VERSION = "0.1.0"
CUPS_SERVER = "localhost"
QUEUE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,62}")
PNG_HEADER = b"\x89PNG\r\n\x1a\n"
PNG_END = bytes.fromhex("0000000049454e44ae426082")


class SetupError(Exception):
    """A recoverable operator error."""


def run(args, *, timeout=20, output=None):
    env = os.environ.copy()
    env.update(LC_ALL="C", CUPS_SERVER=CUPS_SERVER, IPP_PORT="631")
    cmd = list(args)
    try:
        result = subprocess.run(
            cmd, stdin=subprocess.DEVNULL,
            stdout=output if output is not None else subprocess.PIPE,
            stderr=subprocess.PIPE, env=env, timeout=timeout, check=False,
        )
    except FileNotFoundError as exc:
        raise SetupError(f"{cmd[0]} is missing; install the documented system packages.") from exc
    except subprocess.TimeoutExpired as exc:
        raise SetupError(f"{cmd[0]} timed out after {timeout} seconds.") from exc
    if result.returncode:
        err = result.stderr.decode("utf-8", errors="replace").strip()
        stdout = (result.stdout or b"").decode("utf-8", errors="replace").strip()
        if cmd[0] == "lpstat" and (err or stdout) == "lpstat: No destinations added.":
            return ""
        if cmd[0] == "scanimage" and cmd[1:] == ["-L"] and "No scanners were identified" in (err + stdout):
            return ""
        raise SetupError(f"{cmd[0]} failed (exit {result.returncode}). "
                         "Check local service status, permissions and device compatibility.")
    return (result.stdout or b"").decode("utf-8", errors="replace")


def cups(command, *args, runner=run):
    return runner([command, "-h", CUPS_SERVER, *args])


@dataclass(frozen=True)
class Device:
    uri: str
    label: str


@dataclass(frozen=True)
class Plan:
    queue: str
    printer: Device
    model: str
    share: bool


def list_usb(*, runner=run):
    rows = cups("lpinfo", "--timeout", "5", "-v", runner=runner)
    devices = {}
    for line in rows.splitlines():
        cols = line.split(maxsplit=1)
        if len(cols) == 2 and cols[0] == "direct" and cols[1].startswith("usb://"):
            uri = cols[1]
            try:
                value = urlsplit(uri)
            except ValueError:
                continue
            if not (value.netloc and value.path.strip("/")) or any(c.isspace() for c in uri):
                continue
            maker = unquote(value.netloc)
            model = unquote(value.path.strip("/"))
            label = model if model.casefold().startswith(maker.casefold() + " ") else f"{maker} {model}"
            devices[uri] = Device(uri, display(label))
    return [devices[u] for u in sorted(devices)]


def display(value):
    return "".join(c if c.isprintable() else " " for c in value).strip()[:160]


def ipp_device(uri):
    try:
        p = urlsplit(uri)
        _ = p.port
    except ValueError as exc:
        raise SetupError("Invalid IPP URI.") from exc
    if (p.scheme not in {"ipp", "ipps"} or not p.hostname or not p.path.strip("/")
            or p.username is not None or p.password is not None or p.fragment or p.query
            or any(c.isspace() or ord(c) < 32 for c in uri)):
        raise SetupError("Use an explicit ipp:// or ipps:// printer endpoint without credentials.")
    return Device(uri, "manually selected IPP endpoint")


def pick(items, index, singular, option):
    if not items:
        raise SetupError(f"No {singular} detected; check cable, backend/driver and device permissions.")
    if index is None and len(items) != 1:
        raise SetupError(f"{len(items)} devices detected; run probe, then select with {option}.")
    number = 1 if index is None else index
    if number < 1 or number > len(items):
        raise SetupError(f"{option} must be between 1 and {len(items)}.")
    return items[number - 1]


def list_models(*, runner=run):
    result = cups("lpinfo", "-m", runner=runner)
    return [tuple(x.split(maxsplit=1)) for x in result.splitlines() if len(x.split(maxsplit=1)) == 2]


def normalized(label):
    words = re.findall(r"[a-z0-9]+", label.casefold())
    return " ".join(word for i, word in enumerate(words) if i == 0 or word != words[i - 1])


def choose_model(printer, requested, models):
    if requested:
        if requested in {"raw", "everywhere"} or not any(key == requested for key, _ in models):
            raise SetupError("For USB, use an installed driver ID from models; raw/everywhere are not USB drivers.")
        return requested
    description = normalized(printer.label)
    if not description:
        raise SetupError("USB printer returned no usable model name; select a driver with --model.")
    candidates = {
        key for key, name in models
        if key not in {"raw", "everywhere"}
        and normalized(name.split(",", 1)[0]) == description
    }
    if len(candidates) != 1:
        raise SetupError(f"No unique installed driver for {printer.label!r} "
                         f"({len(candidates)} exact matches). Run models --filter and pass --model.")
    return candidates.pop()


def read_queues(*, runner=run):
    data = cups("lpstat", "-v", runner=runner)
    queues = {}
    for line in data.splitlines():
        m = re.fullmatch(r"device for ([^:\s]+):\s+(.+)", line)
        if m:
            queues[m[1]] = m[2]
    if data.strip() and not queues:
        raise SetupError("CUPS returned an unrecognized queue listing; no changes made.")
    return queues


def read_sharing(*, runner=run):
    values = dict(line.split("=", 1) for line in cups("cupsctl", runner=runner).splitlines() if "=" in line)
    keys = ("_remote_any", "_remote_admin", "_share_printers")
    if not all(values.get(key) in {"0", "1"} for key in keys):
        raise SetupError("CUPS sharing policy could not be verified; no queue was created.")
    if values["_remote_any"] == "1" or values["_remote_admin"] == "1":
        raise SetupError("CUPS permits remote administration or printing from other subnets. "
                         "Review server access policy before using --share-lan.")
    return values["_share_printers"] == "1"


def apply(plan, *, runner=run):
    """Add one new queue; never reconfigure an existing one."""
    if not QUEUE.fullmatch(plan.queue):
        raise SetupError("Queue name must have 1–63 letters, digits, underscores or hyphens.")
    queues = read_queues(runner=runner)
    existing = {name.casefold(): uri for name, uri in queues.items()}
    if plan.queue.casefold() in existing:
        if existing[plan.queue.casefold()] == plan.printer.uri:
            return "Existing queue kept unchanged. Verify its driver/sharing in CUPS."
        raise SetupError("That queue already belongs to a different printer. Choose another --queue.")
    if plan.printer.uri in queues.values():
        raise SetupError("This printer already has a CUPS queue. Use that queue rather than duplicating it.")
    sharing_on = read_sharing(runner=runner) if plan.share else False
    # Keep the new queue private until optional global sharing is ready.
    cups("lpadmin", "-p", plan.queue, "-E", "-v", plan.printer.uri, "-m", plan.model,
         "-o", "printer-is-shared=false", runner=runner)
    if plan.share:
        try:
            if not sharing_on:
                cups("cupsctl", "--share-printers", runner=runner)
            cups("lpadmin", "-p", plan.queue, "-o", "printer-is-shared=true", runner=runner)
        except SetupError as exc:
            raise SetupError(f"Queue {plan.queue!r} was created; sharing did not complete. "
                             "Check the queue and the server-wide sharing setting before retrying.") from exc
    return f"Created CUPS queue: {plan.queue}. No test page was sent."


def list_scanners(*, runner=run):
    result = runner(["scanimage", "-L"], timeout=30)
    devices = {}
    for line in result.splitlines():
        m = re.fullmatch(r"device [\x60'](.+?)' is an?\s+(.+)", line.strip())
        if m and not m[1].startswith("-"):
            label = display(m[2])
            if not re.search(r"\b(webcam|camera)\b", label, re.IGNORECASE):
                devices[m[1]] = Device(m[1], label)
    return [devices[key] for key in sorted(devices)]


def scan(device, path, *, runner=run):
    path = Path(path)
    if path.suffix.lower() != ".png":
        raise SetupError("The scan output must end in .png.")
    if os.path.lexists(path):
        raise SetupError("Output already exists; it will not be overwritten.")
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(prefix=".lan-print-scan-", dir=path.parent, delete=False) as f:
            tmp = Path(f.name)
            runner(["scanimage", "-d", device.uri, "--format=png"], timeout=180, output=f)
            f.flush()
        with tmp.open("rb") as source:
            if source.read(8) != PNG_HEADER or tmp.stat().st_size < 45:
                raise SetupError("SANE did not produce PNG data; no output was published.")
            source.seek(-len(PNG_END), os.SEEK_END)
            if source.read() != PNG_END:
                raise SetupError("SANE PNG is incomplete; no output was published.")
        try:
            os.link(tmp, path)  # Atomic no-clobber publication on the destination filesystem.
        except FileExistsError as exc:
            raise SetupError("Output appeared during scanning; it was not overwritten.") from exc
        return path
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def probe(*, runner=run):
    worked = 0
    for name, func in (("USB printers", list_usb), ("SANE scanners", list_scanners)):
        try:
            found = func(runner=runner)
        except SetupError as exc:
            print(f"{name}: {exc}", file=sys.stderr)
            continue
        worked += 1
        print(f"{name}: {len(found)}")
        for number, device in enumerate(found, 1):
            print(f"  {number}. {device.label}")
    return 0 if worked else 2


def parser():
    root = argparse.ArgumentParser(description=__doc__)
    root.add_argument("--version", action="version", version=VERSION)
    sub = root.add_subparsers(dest="command", required=True)
    sub.add_parser("probe", help="List detected USB printers and SANE scanners (read-only)")
    models = sub.add_parser("models", help="List locally installed CUPS drivers")
    models.add_argument("--filter", default="")
    setup = sub.add_parser("setup", help="Preview or create one printer queue and optionally share it")
    setup.add_argument("--queue", default="lan-printer")
    selection = setup.add_mutually_exclusive_group()
    selection.add_argument("--printer", type=int, help="USB printer number from probe")
    selection.add_argument("--ipp-uri", help="Explicit endpoint for an IPP Everywhere printer")
    setup.add_argument("--model", help="Exact installed CUPS driver ID for USB")
    setup.add_argument("--apply", action="store_true", help="Apply instead of previewing")
    setup.add_argument("--share-lan", action="store_true", help="Opt in to same-subnet CUPS sharing")
    setup.add_argument("--require-scanner", action="store_true", help="Require SANE discovery before print setup")
    scan_cmd = sub.add_parser("scan", help="Acquire one PNG using a supported SANE backend")
    scan_cmd.add_argument("--scanner", type=int, help="scanner number from probe")
    scan_cmd.add_argument("--output", required=True)
    return root


def main(argv=None, *, runner=run):
    args = parser().parse_args(argv)
    try:
        if args.command == "probe":
            return probe(runner=runner)
        if args.command == "models":
            for key, name in list_models(runner=runner):
                if args.filter.casefold() in (key + " " + name).casefold():
                    print(f"{display(key)}\t{display(name)}")
            return 0
        if args.command == "scan":
            device = pick(list_scanners(runner=runner), args.scanner, "SANE scanner", "--scanner")
            print(f"Saved {scan(device, args.output, runner=runner)}.")
            return 0
        if not QUEUE.fullmatch(args.queue):
            raise SetupError("Queue name must have 1–63 letters, digits, underscores or hyphens.")
        if args.require_scanner and not list_scanners(runner=runner):
            raise SetupError("No SANE scanner detected; no printer setup attempted.")
        if args.ipp_uri:
            if args.model:
                raise SetupError("--model is only for USB printers; IPP mode uses everywhere.")
            printer, model = ipp_device(args.ipp_uri), "everywhere"
        else:
            printer = pick(list_usb(runner=runner), args.printer, "USB printer", "--printer")
            model = choose_model(printer, args.model, list_models(runner=runner))
        plan = Plan(args.queue, printer, model, args.share_lan)
        if not args.apply:
            print(f"Preview only: queue={plan.queue}; printer={plan.printer.label}; "
                  f"driver={plan.model}; share_lan={'yes' if plan.share else 'no'}")
            return 0
        print(apply(plan, runner=runner))
        return 0
    except (SetupError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
