# DhanFlip V4 — NIFTY/SENSEX Options Scanner + Auto-Executor + Web Dashboard

**Windows + Linux · headless engine with a local web dashboard · 3-minute option-premium charts · DhanHQ paid data · local SQLite cache.**

This build is the **dashboard-only** distribution: no Tkinter desktop app and no
ChatGPT/MCP/tunnel components. Everything runs headless and is controlled from the
**web dashboard at `http://127.0.0.1:8767`** (localhost only) plus a small CLI.

The engine scans NIFTY/SENSEX option-premium candles on 3-minute bars, applies the
`Nifty/Sensex Flip 2026` strategy rules, and (optionally) executes orders automatically
via Dhan **Super Orders** with broker-side target + stop loss. TradingView is not used.

## QUICK START

```bash
# Linux (one-time install, then launch)
sudo apt install python3-venv          # Python 3.11/3.12 required
bash INSTALL_LINUX.sh
bash START_LINUX.sh                    # or: .venv/bin/python -m dhanflip
```

```text
Windows: double-click INSTALL_WINDOWS.cmd once, then the "DhanFlip V4"
Desktop/Start-Menu shortcut (or START_WINDOWS.bat).
```

Either way the engine starts and prints the dashboard URL. Open
**http://127.0.0.1:8767** in your browser.

### Daily setup (live mode)

1. `config/settings.yaml` → `mode: live`
2. `.env` → fresh `DHAN_ACCESS_TOKEN` (Dhan tokens expire ~daily; generate at
   web.dhan.co → Profile → Trading & Data APIs). Or run `python -m dhanflip token`
   and paste it once — it validates and saves to `.env` (mode 0600).
   The dashboard also has a **Dhan connection** card to save credentials and
   restart the engine in place.
3. Your **static IP must be whitelisted** on the Dhan account for order APIs.
4. Keep `execution.dry_run: true` until you have watched dry-run signals behave
   correctly for a full session; only then flip it from the dashboard
   (**Switch to LIVE** button, with typed confirmation).

## THE DASHBOARD (`http://127.0.0.1:8767`)

| Tab | Contents |
|---|---|
| **Overview** | Engine health strip, live pipeline (fetch → process → signal), KPIs (spot/ATM, available capital, P&L today, API usage vs Dhan limits, token validity, IP order permission), open positions with live marks, order-firing signals with alerts, signal audit (accepted/rejected), exit history, event log. Also: **trading scope** checkboxes (which indices may trade), **Dhan credentials** card (save & restart), **DRY-RUN/LIVE** toggle. |
| **Week signals** | Every journal signal this week, grouped by day. |
| **Inspector** | Per-contract 3-minute bars with recomputed EMA50/200, VWAP, ATR, SuperTrend and per-bar filter verdicts — compare against your Dhan chart. |
| **Settings** | Whitelisted strategy/scanner/execution fields, editable live; persisted in `config/dashboard_overrides.yaml` (never mangles the commented `settings.yaml`). |

The dashboard binds **127.0.0.1 only** and rejects non-localhost Host headers
(DNS-rebinding guard). No trading controls beyond the documented scope/dry-run/
credential writes.

## CLI COMMANDS

```bash
python -m dhanflip              # default = trade: scanner + auto-executor + dashboard
python -m dhanflip trade        # same as above (Ctrl+C to stop)
python -m dhanflip summary      # today's journal stats (trades, P&L), works after the session
python -m dhanflip token        # interactive daily token refresh (validates, saves .env)
python -m dhanflip status       # last persisted scanner state
python -m dhanflip scan-once    # one scan, print JSON (do NOT run beside `trade`)
python -m dhanflip monitor      # read-only scanner loop, no orders, no dashboard
python -m dhanflip backtest     # theoretical replay → backtest_report.csv (NOT proven performance)
python -m dhanflip demo-report  # offline demo scan + recent history
```

`trade` requires `mode: live` and `execution.enabled: true`. A single-instance lock
(`data/scanner.lock`) prevents two engines sharing the account's API quota.

## EXECUTION POLICY (`dhanflip/executor.py` + `dhanflip/trader.py`)

- **ATM strike only** per traded index (CE or PE as signalled); BUY only, shorts never sold.
- Size = max lots purchasable from available capital (95% utilisation, sanity-capped).
- **One open position at a time**; no new entries at/after **15:00 IST**.
- Automatic square-off at **15:20 IST** (cancel Super Order legs + MARKET SELL of the
  actual open quantity; skipped entirely if the broker is already flat).
- Entries are Dhan **Super Orders** carrying broker-side target + stop loss, so exits
  stay protected even if this process dies.
- `dry_run: true` logs/simulates only — no order endpoint is called.
- Startup preflight verifies the token (`/profile`), IP whitelisting (`/ip/getIP`) and
  prints available capital; auth failures give explicit fix instructions.
- Broker-side exits are reconciled from the positions API; the journal is corrected with
  actual fills from `/v2/trades`. Holiday-aware (idles on NSE holidays, `config/holidays.txt`).
- 24/7 systemd user service: `bash deploy/install-systemd.sh`
  (logs: `journalctl --user -u dhanflip-trade -f`).

## STRATEGY (3-MINUTE OPTION PREMIUM)

- Source: individual CE/PE **option-premium** OHLCV, not the underlying index price.
- Dhan v2 provides 1-minute bars; we aggregate **exactly three contiguous complete
  1-minute bars** anchored at 09:15 IST, discarding incomplete buckets. No lookahead.
- EMA50/EMA200, SuperTrend ATR10 ×4, session HLC3 VWAP, 21-volume VCB, primary
  green-flip logic, EMA200/ST proximity gates and structural stops follow the original
  Pine rule design (`original_strategy/`, mapped in `docs/STRATEGY_MAP.md`).
- NIFTY +20 / SENSEX +50 premium-point auto targets; structural SL capped at 40 points;
  entry cutoff 15:00; EOD 15:20.
- The recommendation gate is separate from the raw Pine rules: suppresses stale quotes,
  wide spreads, risk excess and post-cutoff entries.
- Cached SQLite 1-minute OHLCV + fetch watermarks avoid re-downloading history;
  conservative REST throttle (data ≥0.27 s, quote ≥1.15 s, chain ≥3.25 s spacing,
  95,000-call/day safety budget).

## TESTING

```bash
python -m pytest -q             # after activating .venv — fully offline (mock/synthetic)
```

Offline green tests are **not** live certification: real Dhan API behaviour, account
data entitlements and actual fills can only be validated on your machine/account.

## SOURCE TREE

```text
DhanFlip_V4/
  INSTALL_LINUX.sh / INSTALL_WINDOWS.cmd / INSTALL_WINDOWS.ps1
  START_LINUX.sh / START_WINDOWS.bat / RUN_TESTS.*
  PUBLISH_GITHUB.sh / PUBLISH_GITHUB_WINDOWS.ps1
  .github/workflows/ci.yml
  .env.example / requirements.txt / .gitignore / pytest.ini
  config/settings.yaml            # + dashboard_overrides.yaml (generated)
  dhanflip/
    __main__.py     # CLI entry (default: trade)
    scanner.py      # concurrent cache-first 3m scanner
    strategy.py     # Pine v6 rule port (no orders here)
    indicators.py   # EMA/RMA/ATR/SuperTrend/VWAP
    bars.py         # 1m -> 3m aggregation, IST alignment
    dhan.py         # read-only DhanHQ v2 client + rate limiter
    trader.py       # Dhan order endpoints (Super Orders, positions, funds)
    executor.py     # signal -> order execution, EOD square-off, journal
    dashboard.py    # local web dashboard (127.0.0.1:8767)
    store.py        # SQLite candle cache + signal/trade journal
    config.py       # settings + .env handling
    feed.py         # optional WebSocket quote feed
    holidays.py     # NSE holiday calendar
    singleinstance.py  # exclusive engine lock
    replay.py / demo.py  # theoretical backtest / offline demo data
  deploy/           # systemd user service for 24/7 operation
  docs/             # PIPELINE, STRATEGY_MAP, VERIFICATION, changelogs
  original_strategy/  # user's Pine v6 reference (master specification)
  tests/            # offline pytest suite
```

## SAFETY / DISCLAIMERS

- **LIVE mode places real-money orders.** Long option buying can lose the entire
  premium; prices may gap and fills can differ materially from signals.
- This is **not investment advice** or a guaranteed stop-loss system. Verify positions
  in the Dhan app, especially after errors or process death.
- The engine needs your PC, internet, market feed and valid daily API credentials to
  be operational; no signal speed or performance is guaranteed.
- Journal P&L figures are estimates unless corrected by actual broker fills.

### Official references

- [Dhan API + limits](https://dhanhq.co/docs/v2/)
- [Dhan historical 1-minute API](https://dhanhq.co/docs/v2/historical-data/)
- [Dhan option chain + expiry](https://dhanhq.co/docs/v2/option-chain/)
- [Dhan instrument master](https://dhanhq.co/docs/v2/instruments/)
- [Dhan market feed](https://dhanhq.co/docs/v2/live-market-feed/)
