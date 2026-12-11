# DhanFlip AutoTrader

**An educational Python project for NIFTY/SENSEX options scanning, optional NIFTY automated execution through DhanHQ, and optional read-only ChatGPT MCP integration.**

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE.txt)

> **Educational use only — not investment advice.** I am not a SEBI-registered investment adviser or research analyst. This project is provided for educational and research purposes only, and its signals are not recommendations to buy or sell securities. Trading, especially derivatives trading, involves substantial risk. You use this software entirely at your own risk. To the maximum extent permitted by applicable law, I and the project's contributors are not responsible for any losses, damages, or costs arising from its use, including trading losses, software errors, failed orders, or service interruptions. No returns or trading outcomes are guaranteed.

## Overview

- **Scanner:** NIFTY/SENSEX CE/PE option-premium signals with a desktop GUI and local SQLite cache.
- **Optional auto-executor:** NIFTY ATM orders, a local dashboard, and trade journaling.
- **Dry-run execution:** enabled in the supplied settings; live orders require explicitly disabling dry-run.
- **Optional MCP:** read-only access to cached scanner data for an authorized ChatGPT connection.
- **Platforms:** Windows and Linux; Python 3.11 or 3.12.

**Bundled configuration:** `mode: live`, `execution.enabled: true`, and `execution.dry_run: true`. Set `mode: demo` for synthetic scanner data without Dhan credentials. Live market data requires your own Dhan credentials and applicable subscription; live order execution is a separate setting.

### Documentation

- [Getting started](START_HERE.md)
- [Strategy rules](docs/STRATEGY_MAP.md)
- [Execution pipeline](docs/PIPELINE.md)
- [Optional MCP setup](docs/MCP_SETUP.md)
- [Verification and limitations](docs/VERIFICATION.md)

**V3.1 maintenance update:** Window close + tunnel settings persistence fixes. Read [`docs/V3_1_FIXES.md`](docs/V3_1_FIXES.md).

**Windows + Linux · desktop launch after initial setup · 3-minute option-premium charts · DhanHQ paid data · local SQLite cache · optional automated execution.**

This software runs in two modes: an **advisory scanner** (default — no broker writes) and an
**auto-executor** (new, see below). The strategy can generate a BUY signal on a CE or a PE
premium chart; SHORT is disabled by default, exactly as in the user-supplied Pine settings.
TradingView is not used.

## AUTOMATED EXECUTION (`trade` command — added 2026-12-09)

`dhanflip/executor.py` + `dhanflip/trader.py` add order execution on top of the read-only
scanner. Policy: **NIFTY ATM strike only**, size = max lots purchasable from available
capital (95% utilisation, sanity-capped), **one open position at a time**, no new entries
at/after 15:00 IST, and an automatic square-off at 15:20 IST (cancel Super Order legs +
MARKET SELL). Entries are Dhan **Super Orders** carrying broker-side target + stop loss,
so exit instructions can remain at the broker if this process stops. Stop-loss and target orders do not guarantee execution or limit the actual loss.

Setup:

1. `config/settings.yaml` → `mode: live`
2. `.env` → fresh `DHAN_ACCESS_TOKEN` (Dhan tokens expire daily; generate at
   web.dhan.co → Profile → Trading & Data APIs)
3. Your **static IP must be whitelisted** on the Dhan account — required for all order APIs
4. Keep `execution.dry_run: true` until you have watched dry-run signals behave correctly
   for a full session; only then set it to `false`

Run headless: `python -m dhanflip trade` (Ctrl+C to stop). The GUI/scanner behaviour is
unchanged. Offline tests: `tests/test_executor.py` (no credentials or network needed).
Broker-side exits (target/SL fills) are reconciled from the positions API and journaled
automatically; the manual trade journal records every executed trade.

Extras in this build:

- **Dashboard**: while `trade` runs, a read-only status page is served at
  `http://127.0.0.1:8767` (localhost only; port via `execution.dashboard_port`).
  Shows mode badge (DRY-RUN/LIVE), spot/ATM, available capital, open positions,
  today's trades + realized journal P&L, latest signals and the event log.
  No trading controls by design — mutation stays in the CLI.
- **Startup preflight**: on start it verifies the token (`/profile`), IP whitelisting
  for order APIs (`/ip/getIP`, warns loudly if `ordersAllowed=false`) and prints
  available capital. Auth failures (HTTP 401/403, e.g. expired daily token) are
  flagged with explicit fix instructions instead of cryptic errors.
- **`summary` command**: `python -m dhanflip summary` prints today's journal stats
  (trades, closed/open, realized P&L) any time, even after the session ended.
- **Partial-fill safety**: the EOD square-off sells the *actual* open quantity
  reported by the positions API (and skips the SELL entirely if the broker is
  already flat, e.g. target/SL filled first). Stopping the process inside the
  15:20–15:30 window also triggers a best-effort square-off before exit.
- **Session summary**: printed automatically when `trade` stops.
- **True fill prices**: when a trade closes, the journal is corrected with
  actual BUY/SELL fills from Dhan's trade book (`/v2/trades`); realized P&L
  in `summary`/dashboard then reflects real fills, not mark estimates.
- **`token` command**: `python -m dhanflip token` prompts for a fresh Dhan
  access token (hidden input), validates it against `/profile`, and saves it
  to `.env` (mode 0600) — the daily token refresh in one step.
- **Holiday calendar**: the engine idles on NSE holidays (verified dates in
  `dhanflip/holidays.py`; add future ones to `config/holidays.txt`, one
  YYYY-MM-DD per line). Unknown dates are always trading days (fail-safe).
- **Auto-start**: `bash deploy/install-systemd.sh` installs a systemd user
  service running `trade` 24/7 (the engine gates to IST market hours itself)
  that survives reboots. Logs: `journalctl --user -u dhanflip-trade -f`.

The original `Nifty/Sensex Flip 2026` Pine Script v6 is retained in `original_strategy/`. The Python implementation in `dhanflip/strategy.py` reproduces the rule structure, but live-equivalence to every Pine/TradingView numerical and backtest detail is **not guaranteed**; see `docs/VERIFICATION.md`.

## QUICK INSTALL

### Windows 10/11 (64-bit)

1. Install **Python 3.11 or 3.12 (64-bit)** and enable Python launcher (`py`). Internet is needed on first setup.
2. Extract the release ZIP into a **permanent** folder, e.g. `C:\DhanFlip_V3` (do not move it after creating shortcuts).
3. **Double-click `INSTALL_WINDOWS.cmd` once.** It creates a local `.venv`, installs Python requirements, tests imports and creates **Desktop + Start Menu shortcuts** in your current user account (no administrator rights required).
4. Thereafter double-click **DhanFlip V3** on Desktop (or in Start Menu).
5. Alternative: run `START_WINDOWS.bat`; tests: `RUN_TESTS.bat`.

The installer is a **source/venv installer** (Python remains required), not a compiled `.exe` or an MSI. It creates shortcuts but does not install to Program Files.

### Ubuntu / Linux Mint / Debian (X11 or desktop environment with Tk support)

```bash
sudo apt install python3-tk python3-venv
cd /path/to/DhanFlip_MCP_V3
bash INSTALL_LINUX.sh
```

Then open **DhanFlip V3 - Options Terminal** from your Applications menu. Alternative: `bash START_LINUX.sh`.

On Wayland, Tk works if the desktop provides the necessary GUI compatibility; headless servers cannot show the GUI.

### First launch: DEMO vs LIVE

- **DEMO** uses deterministic synthetic options (clearly labeled) and never represents the current exchange market. Select `mode: demo` in `config/settings.yaml` before launch to use it; the bundled configuration selects live data.
- **LIVE**: click **Dhan Credentials**, enter Client ID + DhanHQ access token (stored in `.env` locally), click **Test Dhan API**, choose `live` in **Data**, then **Apply**. An active paid market-data subscription is needed for Dhan API historical/options data.
- Check the actual instruments, timestamps, expiry/lot sizes, quote spread and risk flags. The first live scan needs historical 1-minute data for indicator warm-up and can take longer than cached scans.
- Access tokens may expire; update credentials and restart DhanFlip after changing them.

## INTEGRATED GUI CONTROLS

| Button/tab | Behavior |
|---|---|
| Start/Stop Scanner | Owns Dhan REST/WebSocket connection and computes the signals (no broker writes) |
| Refresh | One-off scan, skipping overlapping requests |
| Dhan Credentials / Test Dhan API | Save token locally / read `GET /profile` |
| Start/Stop MCP | Starts/stops **cache-only** read-only HTTP server on `127.0.0.1:8766/mcp` |
| Configure Tunnel | Choose existing `tunnel-client` binary, **dedicated DhanFlip** YAML profile, local control-plane key |
| Connect ChatGPT | Starts local MCP, then your configured tunnel-client; displays launch/health status |
| Stop Tunnel | Stops only tunnel started by this instance |
| Signals | Contracts, data freshness, latest indicator values, rejection reasons, proposal details |
| 3-minute option chart | Locally cached OHLCV, EMA50/200, VWAP, SuperTrend; charts drawn off UI thread |
| Manual trade journal | User-reported entries/exits and *pre-cost* P&L, does not verify Dhan broker fills |
| Strategy & Risk Settings | Editable original indicator inputs and scanner risk constraints (restart to apply) |
| Diagnostics | Process status, cache state, request counters, local logs/health checks |

Signals trigger the built-in desktop bell only in LIVE mode when a newly eligible `MANUAL_REVIEW` signal appears.

## 3-MINUTE INDICATOR AND Dhan RATE-LIMIT DESIGN

- Source: individual CE/PE **option-premium** OHLCV, not NIFTY/SENSEX underlying price.
- Dhan v2 provides 1-minute (not native 3-minute) intraday bars; we aggregate **exactly three contiguous complete 1-minute bars** anchored at 09:15 IST, discarding incomplete buckets. No lookahead or fabricated candles.
- EMA50/EMA200, SuperTrend ATR10 x4, session HLC3 VWAP, 21-volume VCB, primary green-flip/extended 15-bar logic, EMA200/ST proximity gates and structural stops follow original rule design.
- NIFTY +20, SENSEX +50 **premium points** auto targets; structural SL capped at max 40 points; longs enabled/shorts disabled, entry cutoff 15:00, EOD 15:20 advisory.
- Recommendation gate is separate from the raw Pine rules: suppress stale quotes, wide spreads, risk excess, duplicate open manual positions and **new recommendations after the cutoff**.
- Cached SQLite 1-minute OHLCV and fetch watermarks avoid re-downloading historical data on every scan/restart. Only newly completed bar data is requested; scanner workers share one limiter.
- Conservative REST throttle: data ≥0.27 sec spacing, quote ≥1.15 sec, option-chain ≥3.25 sec, bounded retries/backoff, max 95,000 calls per process-day. Dhan's published API limits and terms may change; check live usage.
- For **20 contracts**, the initial historical download is significantly slower; subsequent unchanged-bar scans are cached, but API latency varies. Do not run another independent Dhan client that shares the account's rate quota without coordinating limits.

## CHATGPT MCP / TUNNEL (OPTIONAL)

The **local MCP is not a Dhan connector**: it reads the GUI-owned scanner's SQLite snapshots; this avoids a second API client fetching duplicate market data. The tunnel only transports those MCP outputs to a connected, authorized ChatGPT app. **Tunnel health does not establish that ChatGPT has installed/authorized the connector**.

1. Obtain an actual OpenAI `tunnel-client` compatible binary and your separately provisioned tunnel ID/runtime key.
2. Copy `config/tunnel.example.yaml` to `config/tunnel.local.yaml`, replace `REPLACE_WITH_YOUR_TUNNEL_ID`, and keep the main MCP address `http://127.0.0.1:8766/mcp`.
3. GUI → **Configure Tunnel** → choose your tunnel-client executable, local YAML profile, enter the **control-plane runtime key**. It is saved only in ignored local `.env.tunnel` (never enter your Dhan token there).
4. GUI → **Connect ChatGPT**. This launches MCP then tunnel. Open tunnel admin UI at `http://127.0.0.1:8082/ui` if your example YAML is used. Check `/readyz`. Complete the connector authorization within ChatGPT; this is a separate manual account step.
5. Once authorized, ask ChatGPT for scanner status, qualifying signals, rejection reasons or the manual trade journal. **No MCP tool can place any Dhan order.**

If you already use `tunnel-client` for CraftApps, do not reuse the same main MCP profile as-is. V3 checks the chosen YAML routes `main` **exactly** to `127.0.0.1:8766/mcp` and blocks misdirected profiles. Use a **separate tunnel registration and admin port** when operating both simultaneously. See `docs/MCP_SETUP.md`.

## TESTING

```bash
python -m pytest -q             # after activating .venv
python -m dhanflip scan-once     # do NOT run a second live scanner alongside the GUI
python -m dhanflip status
python -m dhanflip backtest      # theoretical replay, NOT proven real-market performance
```

Tests are offline (mock/synthetic). The GUI also has an Xvfb/Linux headless smoke-test verification in the delivery report. **Authenticated live Dhan API behavior and actual ChatGPT tunnel registration cannot be validated without your account/desktop.** Do not interpret offline green tests as first-time-right live certification.

## GITHUB PUBLISHING

This project is intended for public educational sharing under the MIT license. Source includes `.github/workflows/ci.yml` (offline tests on Windows/Linux and Python 3.11/3.12), publishing helper scripts, and a `.gitignore` that excludes local credentials and trading data. The legacy helpers default to a different repository (`GadatheGod/DhanFlip-MCP`); review their destination and visibility before using them.

```bash
bash PUBLISH_GITHUB.sh
```

Windows PowerShell: `powershell -ExecutionPolicy Bypass -File .\PUBLISH_GITHUB_WINDOWS.ps1`.

Publishing requires GitHub permission to create/push the repo; **the ZIP alone does not imply that GitHub has been published**. The scripts explicitly stage only source/documentation filenames, never `.env`, `.env.tunnel`, local SQLite, trade history or logs. Verify `git diff --cached` before publishing.

## SOURCE TREE

```text
DhanFlip_MCP_V3/
  INSTALL_WINDOWS.cmd / INSTALL_WINDOWS.ps1 / START_WINDOWS.bat
  INSTALL_LINUX.sh / START_LINUX.sh
  PUBLISH_GITHUB.sh / PUBLISH_GITHUB_WINDOWS.ps1
  .github/workflows/ci.yml
  .env.example / requirements.txt / .gitignore
  config/settings.yaml / config/tunnel.example.yaml
  dhanflip/{gui,tunnel,scanner,dhan,feed,bars,indicators,strategy,store,mcp_server,...}.py
  original_strategy/ (original user Pine file, no TradingView connection)
  docs/MCP_SETUP.md / docs/VERIFICATION.md / docs/STRATEGY_MAP.md
  tests/
```

## Educational-use and risk disclaimer

- **I am not SEBI registered:** I am not a SEBI-registered investment adviser or research analyst. This software and its documentation are for **educational and research purposes only**, not investment advice or a solicitation to trade.
- **Your responsibility:** You are solely responsible for your trading decisions, account credentials, configuration, orders, and compliance with applicable laws, exchange rules, and broker terms.
- **No liability for losses:** To the maximum extent permitted by applicable law, the author and contributors are not responsible for losses, damages, or costs arising from use of this software, including financial losses, missed opportunities, incorrect signals, failed or duplicate orders, and outages.
- The scanner does not place orders, but the optional `trade` command **can place real broker orders when dry-run is disabled**. Monitor positions and orders directly with your broker. This is not a guaranteed stop-loss system.
- Long option buying can lose the entire premium. Prices may gap; spreads and fills can differ materially from signals. Manual journal estimates exclude fees/slippage unless explicitly recorded separately.
- No guaranteed uninterrupted scanner service; your PC, internet, market feed and API credentials must be operational. No guaranteed signal speed or trading performance.
- Backtests, simulations, and dry-run results do not guarantee future returns or live execution results.

## License

This project is licensed under the **MIT License**. See [LICENSE.txt](LICENSE.txt) for the full permission, copyright, warranty, and liability terms. Third-party dependencies and services retain their own licenses and terms.

### Official references

- [Dhan API + limits](https://dhanhq.co/docs/v2/)
- [Dhan historical 1-minute API](https://dhanhq.co/docs/v2/historical-data/)
- [Dhan option chain + expiry](https://dhanhq.co/docs/v2/option-chain/)
- [Dhan instrument master](https://dhanhq.co/docs/v2/instruments/)
- [Dhan market feed](https://dhanhq.co/docs/v2/live-market-feed/)
- [OpenAI tunnel-client YAML schema](https://github.com/openai/tunnel-client/blob/master/docs/configuration.md)
