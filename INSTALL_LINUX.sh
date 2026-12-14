#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$(realpath -- "${BASH_SOURCE[0]}")")"
APPDIR="$(pwd)"
python3 -m venv .venv
.venv/bin/python -m pip install --disable-pip-version-check -r requirements.txt
mkdir -p "$HOME/.local/share/applications"
cat > "$HOME/.local/share/applications/dhanflip-v4.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=DhanFlip V4 - Options Auto-Trader
Comment=NIFTY & SENSEX 3-minute options scanner, auto-executor and dashboard
Exec=/bin/bash "$APPDIR/START_LINUX.sh"
Path=$APPDIR
Terminal=false
Categories=Office;Finance;
StartupNotify=true
EOF
chmod +x "$HOME/.local/share/applications/dhanflip-v4.desktop" START_LINUX.sh
printf 'Installed DhanFlip V4. Launch it from the Applications menu.\n'
