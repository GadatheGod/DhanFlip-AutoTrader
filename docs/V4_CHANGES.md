# DhanFlip V4 — dashboard-only release

V4 strips the project down to the **headless engine + local web dashboard**.
Version bumped from V3.1 to 4.0.0.

## Removed

- **Tkinter desktop GUI** (`dhanflip/gui.py`) — replaced by the web dashboard.
- **ChatGPT/MCP integration** (`dhanflip/mcp_server.py`, `dhanflip/tunnel.py`,
  `config/tunnel.example.yaml`, `docs/MCP_SETUP.md`, `docs/mcp_client_example.json`).
- Tunnel/MCP regression tests and the tkinter prerequisite in the installers.

## Kept (unchanged behaviour)

- 3-minute option-premium scanner (`scanner.py`, `strategy.py`, `indicators.py`, `bars.py`).
- Auto-executor with Dhan Super Orders, broker-side target/SL, EOD square-off
  (`executor.py`, `trader.py`) — policy identical to V3.1 (ATM only, 95% capital
  sizing, one position, 15:00 cutoff, 15:20 square-off, dry-run default).
- Web dashboard (`dashboard.py`) on `http://127.0.0.1:8767`: Overview, Week
  signals, Inspector, Settings, trading scope, credentials, dry-run/live toggle.
- SQLite cache/journal (`store.py`), rate limiter, holiday calendar, systemd
  24/7 service, offline test suite.

## Changed

- `python -m dhanflip` with no arguments now runs **`trade`** (engine + dashboard)
  instead of the old GUI. Remaining commands: `trade`, `summary`, `token`,
  `scan-once`, `monitor`, `status`, `backtest`, `demo-report`.
- `START_LINUX.sh` / `START_WINDOWS.bat` launch the engine and print the
  dashboard URL; installers no longer require `python3-tk`.
- Default GitHub publish destination renamed to `GadatheGod/DhanFlip-V4`
  (override with `DHANFLIP_GITHUB_REPO`).
- Scanner status `warning` string updated (no longer claims "no order functions").

## Upgrade notes

- Copy your private files into the V4 folder (or keep using the existing ones):
  `.env`, `config/settings.yaml`, `data/market_data.sqlite`,
  `data/instrument_master_detailed.csv`.
- Behaviour of the strategy, execution policy and API rate limits is unchanged
  from V3.1; only the user interface changed.
