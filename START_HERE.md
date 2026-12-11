# DhanFlip AutoTrader — new-user setup

This package includes the current scanner, auto-executor and web dashboard.
Credentials, databases, trading history, logs and virtual environments are excluded.
Read this guide first; some descriptions in the older README predate the dashboard.

## 1. Install

Extract the ZIP into a permanent folder. Install Python 3.11 or 3.12.
Open a terminal in the extracted `DhanFlip_AutoTrader` folder.

Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
```

Windows PowerShell:

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
```

On Windows, replace `python` in the commands below with
`.\.venv\Scripts\python.exe`.

## 2. Enter your own Dhan credentials

Edit `.env` and fill in `DHAN_CLIENT_ID` and `DHAN_ACCESS_TOKEN`.
Use your own Dhan account with the required market-data API access.
Never share the completed `.env`.

Refresh an expiring token using:

```bash
python -m dhanflip token
```

## 3. Start the auto-executor in dry-run

```bash
python -m dhanflip trade
```

Open **http://127.0.0.1:8767** on the same computer.
Start before 09:15 IST; first startup needs time to download candle history.
The engine creates its local runtime data automatically.
Stop with Ctrl+C.

The included settings use live market data with **simulated orders**:

- `mode: live` selects the market-data source.
- `execution.dry_run: true` keeps orders simulated.
- NIFTY and SENSEX; ATM ±2 strikes scanned, CE and PE evaluated independently.
- Buy-only, flip-only entries; first 3-minute candle skipped.
- One open auto position at a time; entry cutoff 15:00, force close 15:20 IST.

The dashboard includes health status, signal audit, open positions and exit history.
Missing telemetry is labeled unavailable. Journal exit prices are estimates;
the audit's rejected tab describes executor decisions, not all rejected strategy flips.

## 4. Enable real orders when ready

Validate dry-run behavior and your settings first. Whitelist your own static IP
with Dhan for order API access. Then use the dashboard's **Switch to LIVE**
control, or stop the engine, set `execution.dry_run: false` in
`config/settings.yaml`, and restart.

Auto sizing uses approximately 95% of available capital, capped at 100 lots;
the scanner's `max_lots` setting is not the auto-executor sizing limit.
Review this behavior before enabling real orders.

Dashboard edits persist in `config/dashboard_overrides.yaml` and can override
`settings.yaml`. Check the dashboard's effective settings.

The desktop launch scripts start the scanner interface. Use the `trade` command
above to run automated execution.
