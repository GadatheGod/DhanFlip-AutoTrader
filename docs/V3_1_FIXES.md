# DhanFlip V3.1 — Tk close and settings persistence hotfix

This maintenance release contains **no changes to the 3-minute option strategy, broker order permissions, or the Dhan API request-rate rules**.

## Fixed

- Closing the main window now starts background cleanup; Tk stays responsive instead of waiting synchronously for the market scanner, MCP process, and tunnel shutdown.
- Added an explicit `Exit` button in the toolbar. Closing is idempotent (multiple clicks are safe) and exits after cleanup or an 8-second failsafe.
- The tunnel configuration window now opens at a readable size, with visible **Save local settings** and **Cancel** buttons on Linux and Windows.
- Tunnel preferences are atomically written to `config/tunnel.local.json`, then immediately read back and verified when Save is clicked. Opening **Configure Tunnel** again shows those saved paths.
- On first configuration, the dialog can discover `config/tunnel.local.yaml` and a Linux `tunnel-client-runtime-cloudflared` binary in the user's Desktop/Downloads, rather than starting with empty paths when those files are present.
- The OpenAI tunnel runtime key may be in either the local `.env.tunnel` (preferred) or a previously used local `.env` file. The GUI only shows whether a key was found; it never displays it.
- Fixed a diagnostics log-redaction expression that could throw an exception when a log file exists.

## Install / upgrade without losing settings

**Option A — Minimal patch:** Close DhanFlip. Extract `DhanFlip_V3_to_V3_1_Hotfix.zip` **into your existing `DhanFlip_MCP_V3/` folder**, preserving relative paths and replacing only `dhanflip/gui.py`, `dhanflip/tunnel.py` and `dhanflip/__init__.py`. Restart with `bash START_LINUX.sh` (Linux) or the existing Desktop shortcut (Windows).

**Option B — Full distribution:** Extract `DhanFlip_MCP_Complete_v3_1_Windows_Linux.zip` in a new folder. Run `INSTALL_LINUX.sh` or `INSTALL_WINDOWS.cmd`. If you want to retain settings/data from the previous folder, copy **privately on your machine** (do not upload them): `.env`, `.env.tunnel`, `config/tunnel.local.json`, `config/tunnel.local.yaml`, `config/settings.yaml`, and `data/market_data.sqlite`.

The project intentionally does **not** bundle any local secret, `.env`, journal, trading history, saved tunnel profile, or real Dhan credentials.

## Test it quickly

1. Open DhanFlip; select **Configure Tunnel**. If this is your first save, enter/browse tunnel executable and YAML profile, then click **Save local settings**.
2. Reopen **Configure Tunnel**. Both location fields should retain their values, even after restarting the application.
3. Click the main window X or **Exit**. The window should close without blocking on a running scan.
4. Linux: `python -m pytest -q` in the project venv. Windows: `RUN_TESTS.bat`.

Offline tests do not establish authenticated Dhan connectivity, a successful MCP handshake, or a registered ChatGPT app connection.
