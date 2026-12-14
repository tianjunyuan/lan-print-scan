#!/usr/bin/env bash
# Optional package/bootstrap helper; no package or service changes by default.
set -euo pipefail
root="$(cd -- "$(dirname -- "$0")" && pwd)"
install=0
hp=0
while (($#)); do
  case "$1" in
    --install-deps) install=1; shift ;;
    --hp) hp=1; shift ;;
    *) break ;;
  esac
done
if ((hp && !install)); then
  printf '%s\n' '--hp requires --install-deps.' >&2
  exit 2
fi
if ((install)); then
  if ((EUID != 0)); then
    printf '%s\n' 'Run the optional package install as root on a Debian-family board.' >&2
    exit 2
  fi
  command -v apt-get >/dev/null && command -v systemctl >/dev/null || {
    printf '%s\n' 'The installer requires apt and systemd; install CUPS/SANE manually on other Linux systems.' >&2
    exit 2
  }
  apt-get update
  packages=(python3 cups cups-client sane-utils)
  if ((hp)); then
    packages+=(printer-driver-hpcups libsane-hpaio)
  fi
  apt-get install -y -- "${packages[@]}"
  systemctl enable --now cups.service
fi
exec python3 "$root/lan_print_scan.py" setup "$@"
