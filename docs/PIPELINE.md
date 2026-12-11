# DhanFlip — Complete Data & Execution Pipeline

**Line-by-line audit of everything that happens from "Dhan sends data" to "order hits Dhan's API".**
Every claim below cites `file:lines` in this repo. Nothing here is assumed — it is what the code does.

Current config baseline (`config/settings.yaml`): SuperTrend factor **4.0**, ATR **10**, EMA50/200,
VWAP-at-flip **on**, EMA200 filter **on**, ST-proximity **on** (1.5×ATR), extended signals **on**
(15 bars), long-only, 3-minute bars, NIFTY + SENSEX, ±2 strikes (5 strikes × CE/PE × 2 = 20 contracts).

---

## 0. The one-picture flowchart

```mermaid
flowchart TD
    A[trade CLI starts<br/>__main__.py:85-99] --> B{Preflight<br/>executor.py:267-300}
    B -->|GET /profile| B1[Token validity]
    B -->|GET /ip/getIP| B2[ordersAllowed?]
    B -->|GET /fundlimit| B3[Available capital]

    B --> C[Main loop every 30s<br/>executor.py:228-253]
    C --> D{Market open?<br/>Mon-Fri, not holiday,<br/>09:00-15:31 IST}
    D -->|no| C
    D -->|yes| E[Scanner.scan_once]

    E --> F{Chain refresh due?<br/>every 900s<br/>scanner.py:300-308}
    F -->|yes| G[DISCOVER contracts<br/>scanner.py:105-173]
    G --> G1[POST /optionchain/expirylist<br/>per index]
    G1 --> G2[POST /optionchain<br/>nearest expiry]
    G2 --> G3[choose_contracts:<br/>ATM ±2 strikes × CE/PE<br/>dhan.py:240-290]

    E --> H[Per contract, 4 parallel workers<br/>scanner.py:314-320]
    H --> I[FETCH missing 1-min candles<br/>POST /charts/intraday interval=1<br/>dhan.py:169-190]
    I --> J[Archive to SQLite<br/>data/market_data.sqlite]
    J --> K[Aggregate 1m → 3m bars<br/>strict: exactly 3 minutes,<br/>session 09:15-15:30<br/>bars.py:30-53]
    K --> L[Indicators: EMA50/200,<br/>SuperTrend 4/10, VWAP, VolMA<br/>indicators.py:51-64]
    L --> M[Strategy.evaluate replays<br/>all bars, detects flips<br/>strategy.py:39-188]
    M --> N{New signal on<br/>the LAST closed bar?}
    N -->|older| O[Save HISTORICAL<br/>to journal only]
    N -->|yes, fresh| P[QUALIFY gate:<br/>live quote, spread,<br/>premium bounds, cutoff<br/>scanner.py:375-463]
    P --> Q[Executor._consider<br/>executor.py:345-406]

    Q --> R{Gate chain<br/>executor.py:345-376, 408-446}
    R -->|any fail| S[Mark SKIP_* in journal]
    R -->|pass| T[Size: lots = 95% capital<br/>÷ premium × lot size<br/>executor.py:368-376]
    T --> U{dry_run?}
    U -->|yes| V[Simulate: log event,<br/>journal position<br/>executor.py:450-451]
    U -->|no| W[POST /super/orders<br/>BUY + targetPrice + stopLossPrice<br/>trader.py:87-110]
    W --> X[Position tracked in state,<br/>dashboard + journal]

    X --> Y{Exits}
    Y -->|broker side| Z[Super Order TGT/SL fills<br/>detected by _reconcile<br/>GET /positions ×2 confirm<br/>executor.py:557+]
    Y -->|15:20-15:30| AA[EOD square-off:<br/>DELETE ENTRY_LEG cascades,<br/>then MARKET SELL<br/>executor.py:497-555]
```

---

## 1. Startup & preflight

`python3 -m dhanflip trade` → `__main__.py:85-99`:

| Step | Code | What happens |
|---|---|---|
| 1 | `__main__.py:90-94` | Refuses to run unless `mode: live` (demo data is never executable) |
| 2 | `__main__.py:95-96` | Reads `DHAN_CLIENT_ID` + `DHAN_ACCESS_TOKEN` from env/`.env` (`config.py:87-91`) |
| 3 | `executor.py:198-205` | Requires `execution.enabled: true` and a trader instance |
| 4 | `executor.py:210` | Clears stale positions from previous sessions |
| 5 | `executor.py:267-300` | **Preflight**: `GET /profile` (token validity), `GET /ip/getIP` (is this IP whitelisted for orders?), `GET /fundlimit` (available ₹) — all logged as events |

## 2. Contract discovery (every 900 s, `chain_refresh_seconds`)

`scanner.py:105-173` — only for indices in the **trading scope** (`set_symbols`, applied at `executor.py:208`):

1. **`POST /v2/optionchain/expirylist`** — payload `{"UnderlyingScrip": 13, "UnderlyingSeg": "IDX_I"}` (NIFTY) / `51` (SENSEX). Underlying IDs are hardcoded in `dhan.py:296` because the instrument master's `UNDERLYING_SECURITY_ID` column is corrupt.
2. Pick the **nearest expiry ≥ today** (`scanner.py:119-126`).
3. **`POST /v2/optionchain`** — payload `{"UnderlyingScrip": 13, "UnderlyingSeg": "IDX_I", "Expiry": "2026-12-15"}`. Response contains the spot `last_price` and the full strike chain (bid/ask/LTP/OI per strike).
4. `choose_contracts` (`dhan.py:240-290`): from the daily-downloaded instrument master CSV, filter `UNDERLYING_SYMBOL=NIFTY`, `OPTION_TYPE∈{CE,PE}`, matching expiry → find ATM index → take **ATM ± `strikes_each_side` (2)** strikes → emit contract dicts with `security_id`, `lot_size` (65 NIFTY / 20 SENSEX), `tick_size`, `segment` (`NSE_FNO` for NIFTY, `BSE_FNO` for SENSEX — `dhan.py:273`).
5. If the contract set changed, the WebSocket feed is re-subscribed (`scanner.py:154-172`).

Result: **20 contracts** (10 NIFTY + 10 SENSEX) at defaults.

## 3. Data collection — 1-minute candles (the only signal input)

`scanner.py:175-220` per contract, every 30 s scan:

- **Watermark logic** (`scanner.py:190-199`): asks Dhan only for minutes **not already in SQLite**. First run: `now − history_days (8)`. Later: from the stored watermark/last candle + 1 min. Max 89 days per request.
- **`POST /v2/charts/intraday`** (`dhan.py:169-190`) — the exact payload:

```json
{
  "securityId": "35028",
  "exchangeSegment": "NSE_FNO",
  "instrument": "OPTIDX",
  "interval": "1",
  "oi": false,
  "fromDate": "2026-12-09 09:15:00",
  "toDate": "2026-12-09 14:45:00"
}
```

- Response parsed by `parse_dhan_candles` (`bars.py:11-27`): epoch-seconds → IST timestamps, coerced numerics, **hard-fails on any NaN or invalid OHLCV** (`bars.py:24-26`) — a corrupt candle can never become a signal.
- Successful response (even empty) archives candles into `data/market_data.sqlite` and advances the fetch watermark (`scanner.py:205-213`).
- **Candle finalization delay**: `toDate` is `now − 10 s` (`scanner.py:177-179`, `candle_finalization_delay_seconds`) so Dhan can't hand us a half-formed minute.

**WebSocket feed** (`feed.py`) is *quote-only* — LSPacket decoding for LTP/bid/ask/OI, used for freshness and spread checks, **never** for indicator candles (`feed.py:53` comment: gaps are possible). REST 1-minute candles are the single source of truth for signals.

## 4. 1-minute → 3-minute aggregation

`bars.py:30-53` — deliberately strict:

1. Keep only bars starting in **09:15 ≤ t < 15:30** IST (`bars.py:39-40`).
2. Bucket each minute against a 09:15 grid: `bucket = 09:15 + 3k minutes` (`bars.py:42-45`).
3. **A bucket becomes a bar only if it contains exactly the 3 expected minutes** 09:15/16/17, :18/19/20, … — any gap kills the whole bar (`bars.py:48-49`). No interpolation, no fake candles.
4. A bar is emitted only once `start + 3min ≤ now − finalization_delay` (`bars.py:50`) — the live bar is never evaluated.
5. Bar = (open of minute 1, max high, min low, close of minute 3, sum volume), **timestamped at bar START** (`bars.py:51`). This is why our signal times look 3 min "early" vs TradingView labels.

Freshness (`bars.py:56-62`): the newest bar must have completed within `max_data_age_seconds` (240 s) or the scan is marked stale.

## 5. Indicators (`indicators.py`) — Pine-faithful arithmetic

| Indicator | Code | Pine equivalent / detail |
|---|---|---|
| EMA 50 / 200 | `indicators.py:7-9` | `ta.ema`: α = 2/(n+1), seeded at first value, `ignore_na` |
| ATR(10) | `indicators.py:26-29` + `rma` 12-23 | `ta.atr` = RMA of true range, **seeded with SMA of first 10** values (exact Wilder seed, `indicators.py:20`) |
| SuperTrend(4, 10) | `indicators.py:32-48` | Bands `HL2 ± 4×ATR`; band-walk rules at lines 40-42 (up-band only ratchets down when price broke it); direction flips at 44-46; final band = the trailing `st` line |
| Volume MA(21) | `indicators.py:56` | rolling mean, `min_periods=21` (no signal before 21 bars) |
| VWAP | `indicators.py:57-61` | **session-anchored**: cumulative Σ(typical×vol)/Σ(vol) reset each IST day |

`enrich()` (`indicators.py:51-64`) adds all columns to the 3-minute frame. All indicators are recomputed from the full archived history on each evaluation (cached per bar-frame identity, `scanner.py:228-233`) — no incremental state that can drift.

## 6. Signal generation (`strategy.py:evaluate`, lines 39-188)

The whole history is replayed bar-by-bar. Per bar `i`:

### 6.1 Flip detection (lines 80-84)
```
direction < 0  → SuperTrend turned GREEN (bullish)
flip_green     = direction<0 now AND previous bar's direction was NOT < 0
```
A **flip** = the first bar of a new SuperTrend trend. (Short side exists in code but `enable_short: false`.)

### 6.2 Session gates (lines 52-57)
- `skip_first_n: 1` — first bar of the day never signals.
- Entry only while `time < 15:00` (`entry_cutoff`) and `time < 15:20` (`force_close`).

### 6.3 The LONG filter chain (lines 140-155) — all must pass
| # | Filter | Line | Config |
|---|---|---|---|
| 1 | `flip_green` (SuperTrend flipped bullish this bar) | 141 | — |
| 2 | `close > EMA50` | 142 | always |
| 3 | `close > VWAP` | 142 | `use_vwap_at_flip: true` |
| 4 | `close > EMA200` | 87 | `use_ema200_filter: true` ← the filter that caused your Dec-7 mismatch |
| 5 | candle `close > open` | 105 | `use_vol_filter: false` → skipped |
| 6 | EMA200-distance block (`dist_ok`, lines 108-123): rejects if EMA200 sits between entry and target, or just above entry | 143 | `use_ema200_dist_filter: false` → skipped |
| 7 | ST-proximity: reject if \|EMA200 − prior ST\| < 1.5×ATR when EMA200 is above price | 94-98 | `use_st_proximity_filter: true` |
| 8 | green-volume surge | 103 | `use_green_vol_filter: false` → skipped |

### 6.4 Extended entry (lines 167-173)
If a flip **failed** the filters, the bar arms a "wait" state. For up to `extend_candles: 15` subsequent bars, any bar passing the same chain (with `use_vwap_at_break` instead) fires an **EXTENDED** signal. Counter resets on a new-day or on success.

### 6.5 What a signal contains (lines 125-138)
```python
{ id, index, bar_start,            # bar START time (confirms at +3min)
  signal_time = bar_start + 3min,  # wall-clock when it is knowable
  direction: 'LONG', setup: 'PRIMARY'|'EXTENDED',
  reference_entry = bar close,
  target  = target(...),           # lines 18-22
  sl      = stop(...),             # lines 25-33
  risk_points, reward_points, signal_atr/vwap/ema50 }
```

**Target** (`strategy.py:18-22`, `target_mode: auto`): NIFTY → `entry + 20`, SENSEX → `entry + 50`.

**SL** (`strategy.py:25-33`, `sl_mode: structural`):
1. `raw = min(VWAP, EMA50)` of that option's own candles;
2. clamp to at most `max_sl_pts: 40` below entry;
3. always at least `max(2 ticks, 0.02%)` below entry.
If raw is NaN (insufficient history) the signal is **dropped**, never guessed (line 29-30).

## 7. From raw signal to CANDIDATE (`scanner.py:222-283, 375-463`)

1. Each signal is stamped with contract identity (security_id, strike, type, expiry, lot, tick, symbol) — `scanner.py:236-255`.
2. **CANDIDATE vs HISTORICAL** (`scanner.py:256-262`): a signal is CANDIDATE only if
   - data is fresh, AND
   - it fired on **the last closed bar** (`bar_start == bars[-1]`), AND
   - its age ≤ `max_quote_age_seconds` (90 s).
   Older ones are journaled as HISTORICAL (that's what fills your Week tab).
3. **Qualification gate** (`_qualify`, `scanner.py:375-463`) fetches a live quote — WebSocket snapshot if < 90 s old, else **`POST /v2/marketfeed/quote`** (`dhan.py:214-215`) — and checks:
   - executable quote exists, bid/ask present;
   - premium within `[min_premium: 5, max_premium: 2000]`;
   - spread `(ask−bid)/mid ≤ max_spread_pct: 3%`;
   - not past `entry_cutoff` / `force_close`.
   Failures don't delete the signal — they annotate `risk_flags` (recommendation WATCHLIST_ONLY vs MANUAL_REVIEW). **The executor re-checks the hard ones itself.**

## 8. Executor decision chain (`executor.py:335-446`)

Every scan cycle, `process()` feeds every CANDIDATE signal through `_consider`:

| Order | Check | Code | Skip reason |
|---|---|---|---|
| 1 | status == CANDIDATE | 346 | (silent) |
| 2 | index in trading scope (dashboard checkboxes) | 348 | (silent) |
| 3 | signal not already acted on | 350 | (silent) |
| 4 | **no open position** (one-at-a-time policy) | 410-411 | `SKIP_OPEN_POSITION` |
| 5 | time < 15:00 | 412-415 | `SKIP_ENTRY_CUTOFF` |
| 6 | time < 15:20 | 416-417 | `SKIP_FORCE_CLOSE_PASSED` |
| 7 | **strike == ATM now** — spot via `POST /v2/marketfeed/quote` on IDX_I (30 s cache), ATM = `floor(spot/interval + 0.5)×interval` | 418-425 | `SKIP_NOT_ATM(strike,atm)` |
| 8 | premium = ask → ltp → estimate; must be > 0 | 430-435 | `SKIP_NO_QUOTE` |
| 9 | spread ≤ 3% re-checked | 436-440 | `SKIP_SPREAD_WIDE` |
| 10 | levels sane: `0 < SL < premium < TGT` after tick-rounding | 441-445 | `SKIP_BAD_LEVELS` |
| 11 | capital: fetch `GET /fundlimit` | 360-361 | — |
| 12 | **sizing**: `lots = floor(available × 0.95 / (premium × lot_size))`, capped at 100 | 368-376 | `SKIP_INSUFFICIENT_FUNDS` |

Dry-run swaps real capital for `dry_run_capital: 200000` so the full path is exercised (`executor.py:362-367`).

Every skip is journaled with its reason — the Week tab / events log is the audit trail.

## 9. The order actually sent to Dhan

`_enter` (`executor.py:448-494`) → `DhanTrader.super_order_buy` (`trader.py:87-110`):

**`POST https://api.dhan.co/v2/super/orders`** with headers `access-token`, `client-id`:

```json
{
  "dhanClientId": "<your client id>",
  "transactionType": "BUY",
  "exchangeSegment": "NSE_FNO",
  "productType": "INTRADAY",
  "orderType": "MARKET",
  "securityId": "35028",
  "quantity": 130,
  "targetPrice": 340.00,
  "stopLossPrice": 305.00,
  "trailingJump": 0
}
```

Field-by-field:
| Field | Source |
|---|---|
| `securityId` | the ATM contract's SECURITY_ID from discovery (option F&O) |
| `exchangeSegment` | `NSE_FNO` for NIFTY, `BSE_FNO` for SENSEX (`executor.py:458`) |
| `quantity` | `lots × lot_size` (e.g. 2 lots × 65 = 130) |
| `targetPrice` | signal target, tick-rounded (`strategy.py:18-22` → `executor.py:442`) |
| `stopLossPrice` | signal SL, tick-rounded (`strategy.py:25-33` → `executor.py:443`) |
| `productType` | INTRADAY (options day-trade; never carried forward) |
| `orderType` | MARKET (entry at market; TGT/SL are broker-side limbs) |

**Dhan holds the target and stop-loss server-side.** Our process is not required to babysit the position for exits — even if this PC dies, TGT/SL live at the broker.

After the response: `orderId` extracted (`trader.py:105`), position written to executor state + SQLite journal (`executor.py:380-396`), a loud event logged with contract/qty/entry/TGT(+₹)/SL(−₹)/order-id (`executor.py:399-406`). Journal failure never orphans a live order (`executor.py:478-485`).

### Exit paths
| Path | Mechanism | Code |
|---|---|---|
| **Target hit** | Dhan fills `targetPrice` limb automatically | broker-side |
| **Stop hit** | Dhan fills `stopLossPrice` limb automatically | broker-side |
| **Detected exit** | `_reconcile`: `GET /v2/positions` every cycle; a position counts as broker-closed only after **2 consecutive confirmations**; fill price corrected from `GET /v2/trades` | `executor.py:557+` |
| **EOD 15:20–15:30** | `DELETE /v2/super/orders/{orderId}/ENTRY_LEG` (cancels all Super Order limbs), then `POST /v2/orders` MARKET SELL of the actual broker quantity | `executor.py:508-555`, `trader.py:112-142` |
| **Process stop in EOD window** | same square-off on shutdown (`_exit_square_off`) | `executor.py:323-332` |

The EOD SELL payload (`trader.py:127-141`): `transactionType: SELL`, `productType: INTRADAY`, `orderType: MARKET`, `validity: DAY`, `disclosedQuantity: 0`, `price: 0`, `correlationId: dfsqHHMMSS`.

## 10. Complete Dhan API inventory

| Endpoint | Method | Purpose | Where | Rate category |
|---|---|---|---|---|
| `/v2/profile` | GET | token validity preflight | `dhan.py:156` | data |
| `/v2/charts/intraday` | POST | 1-min option candles (the signal feed) | `dhan.py:179` | data (≤5/s enforced) |
| `/v2/optionchain/expirylist` | POST | expiry list per index | `dhan.py:195` | chain (1/3 s) |
| `/v2/optionchain` | POST | strike chain + spot LTP | `dhan.py:204` | chain |
| `/v2/marketfeed/quote` | POST | LTP/bid/ask for options + spot | `dhan.py:214` | quote (1/s) |
| `wss://api-feed.dhan.co` | WS | streaming quotes (freshness only) | `feed.py:39` | — |
| `/v2/super/orders` | POST | **entry order + TGT/SL** | `trader.py:104` | orders |
| `/v2/super/orders/{id}/ENTRY_LEG` | DELETE | cancel Super Order (cascades) | `trader.py:114` | orders |
| `/v2/orders` | POST | EOD MARKET SELL | `trader.py:142` | orders |
| `/v2/positions` | GET | reconcile broker exits | `trader.py:145` | orders |
| `/v2/trades` | GET | actual fill prices | `trader.py:155` | orders |
| `/v2/fundlimit` | GET | available capital for sizing | `trader.py:160` | orders |
| `/v2/ip/getIP` | GET | whitelist preflight | `trader.py:148` | orders |

All calls pass through one `RateLimiter` (stricter than Dhan's published limits, with a 95k/day circuit breaker).

## 11. Timing model (why our timestamps differ from TradingView)

- We timestamp bars at **START** (09:15, 09:18, …); TradingView labels at **CLOSE** (09:17:59…). Same bar.
- A signal is *computed* when the 3-min bar completes; `signal_time = bar_start + 3min` (`strategy.py:133`).
- With `process_orders_on_close=false` in Pine, TV paints the label one bar later than the calc bar — compare our `bar_start` to TV's *previous* label when bar-hunting.

## 12. Guarantees (what the code refuses to do)

- No signal from missing/NaN/invalid candles (`bars.py:24-26`, `bars.py:48-49`)
- No signal from an incomplete bar (`bars.py:50`)
- No signal without a computable SL (`strategy.py:29-30`)
- No trade outside 09:00–15:31, holidays, weekends (`executor.py:231-238`)
- No entry ≥ 15:00, forced flat by 15:30 (`executor.py:412-417, 497-504`)
- No second position, no non-ATM strike, no wide spread, no missing quote (`executor.py:408-446`)
- No demo data ever reaches an order (`executor.py:198-201`)
- Order APIs are allowlisted to exactly 2 POSTs + 4 GETs + 1 DELETE (`trader.py:20-21, 47-55`)