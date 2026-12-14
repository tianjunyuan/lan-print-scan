# Quick start

LAN Print & Scan lets computers on the same LAN print to an old USB printer that has no networking of its own. Connect the printer by USB to a Linux board, then share that board's CUPS queue over IPP. It also captures a single PNG from a SANE-compatible scanner. It requires Python 3.10+ plus CUPS/SANE packages; Python alone is not a driver. Tiny MicroPython-only boards and unsupported devices are outside scope.

**Hardware evidence:** the author personally printed from Windows on a LAN without internet using Orange Pi Zero 2W (Ubuntu 22.04), CUPS, and a USB HP LaserJet Pro MFP M126a. That earlier hardware run did not use this installer. This version is checked with synthetic device tests; the real scanner path and the installer on a physical board are not yet validated.

```bash
python3 lan_print_scan.py probe
python3 lan_print_scan.py setup                            # preview
sudo bash bootstrap.sh --install-deps --apply --share-lan  # apt + systemd only
python3 lan_print_scan.py scan --output page.png
```

If dependencies already exist, use `sudo python3 lan_print_scan.py setup --apply --share-lan`. For an explicitly known IPP Everywhere URI, add `--ipp-uri ipp://printer.local/ipp/print` with the actual device endpoint. For a legacy USB device, run `models --filter MODEL` and pass a compatible locally installed driver with `--model DRIVER_ID` if there is no unique exact match. `--printer N` and `--scanner N` select devices from the current probe output. No queue is overwritten and no test page is automatically printed.

On the same trusted LAN, add the Windows printer by URL, e.g. `http://printbox.local:631/printers/lan-printer`; substitute your board's address. Do not forward port 631 to the Internet. Sharing is opt-in and can expose already-shared queues on the same CUPS server. Scanning runs on the board, or remotely over SSH that you already configured; this tool does not open a scanning service or change network settings. Internet is not required after packages and drivers are installed.

See the [Chinese guide](../README.md) for wiring, troubleshooting and recovery.
