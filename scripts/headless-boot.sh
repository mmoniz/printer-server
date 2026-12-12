#!/usr/bin/env bash
#
# Make the Pi boot to a text console instead of the desktop. A print server
# has no use for the panel, PackageKit, colord or udisks2 that the desktop
# session starts, and on a Pi 2 they cost memory, CPU and supply current at
# exactly the moments the board is already short of power.
#
# Takes effect on the next reboot; it deliberately doesn't stop a running
# desktop. Set HEADLESS=0 to keep the desktop (install.sh passes it through).
#
# Safe to re-run. Check first that wifi isn't stored as a per-user secret
# (nmcli -g 802-11-wireless-security.psk-flags connection show <name> should be
# 0); with the desktop gone nothing can supply it and wifi won't reconnect.

set -euo pipefail

HEADLESS="${HEADLESS:-1}"
HEADLESS_TARGET="multi-user.target"

if [[ "$HEADLESS" != 1 ]]; then
    echo "HEADLESS=$HEADLESS: leaving the boot target alone"
    exit 0
fi

current="$(systemctl get-default)"
if [[ "$current" == "$HEADLESS_TARGET" ]]; then
    exit 0
fi

systemctl set-default "$HEADLESS_TARGET"
echo "boot target was $current, now $HEADLESS_TARGET; takes effect on the next reboot"
