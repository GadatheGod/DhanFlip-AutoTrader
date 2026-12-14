#!/usr/bin/env bash
# Install DhanFlip trade as a systemd USER service (runs 24/7; the engine
# itself only acts during IST market hours, and survives reboots).
#
#   Logs:      journalctl --user -u dhanflip-trade -f
#   Stop now:  systemctl --user stop dhanflip-trade
#   Disable:   systemctl --user disable --now dhanflip-trade
set -euo pipefail

DIR="$(cd "$(dirname "$0")/.." && pwd)"
UNIT_DIR="$HOME/.config/systemd/user"
UNIT="$UNIT_DIR/dhanflip-trade.service"

mkdir -p "$UNIT_DIR"
# Prefer the project venv's interpreter (INSTALL_LINUX.sh creates one);
# fall back to the system python for system-wide installs.
PY="$DIR/.venv/bin/python"
[ -x "$PY" ] || PY=/usr/bin/python3
sed -e "s|WorkingDirectory=.*|WorkingDirectory=$DIR|" \
    -e "s|^ExecStart=.*|ExecStart=$PY -m dhanflip trade|" \
    "$DIR/deploy/dhanflip-trade.service" > "$UNIT"

systemctl --user daemon-reload
systemctl --user enable --now dhanflip-trade.service

# Start the service at boot even without an interactive login (may need
# administrator approval once; safe to skip if refused).
loginctl enable-linger "$USER" 2>/dev/null || \
    echo "NOTE: could not enable-linger; service starts at login instead of boot."

echo
echo "Installed: dhanflip-trade.service (user unit)"
echo "  follow logs : journalctl --user -u dhanflip-trade -f"
echo "  status      : systemctl --user status dhanflip-trade"
echo "  disable     : systemctl --user disable --now dhanflip-trade"
