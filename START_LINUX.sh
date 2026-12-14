#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$(realpath -- "${BASH_SOURCE[0]}")")"
mkdir -p logs
if [ ! -x .venv/bin/python ]; then
  echo 'Install once using: bash INSTALL_LINUX.sh' >&2
  exit 1
fi
echo "DhanFlip engine + dashboard starting..."
echo "Dashboard: http://127.0.0.1:8767  (open it in your browser)"
# Redirect fatal startup errors for desktop launches.
exec .venv/bin/python -m dhanflip trade 2>>logs/trade.log
