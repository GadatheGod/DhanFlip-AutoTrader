"""Signal -> order execution for DhanFlip.

Wires fresh scanner signals to Dhan Super Orders (broker-side target + stop
loss), with an automatic EOD square-off. The read-only scanner stays untouched;
this module only consumes its signals.

Execution policy (agreed 2026-12-09):
  - NIFTY ATM strike only (CE or PE as signalled); shorts never sold, only BUY.
  - lots = max purchasable from available capital (95% utilisation, sanity cap).
  - One open auto position at a time; no new entries at/after 15:00 IST.
  - Force square-off (cancel Super Order legs + MARKET SELL) at 15:20 IST.
  - dry_run: true (default) logs and simulates; no order endpoint is called.
"""

from __future__ import annotations
import json
import math
import os
import re
import sys
import threading
import time
from datetime import date, datetime, timedelta, time as dt_time
from pathlib import Path

from .bars import IST, aggregate_3m
from .config import ROOT, secrets
from .dhan import DhanError
from .holidays import is_holiday

NIFTY_STRIKE_INTERVAL = 50

# Dashboard-editable settings: (group, key) -> min for numerics (None = no min).
# Anything not listed here is immutable from the dashboard.
EDITABLE = {
    ("strategy", "factor"): 0.01,
    ("strategy", "atr_period"): 1,
    ("strategy", "ema50_length"): 2,
    ("strategy", "ema200_length"): 2,
    ("strategy", "enable_long"): None,
    ("strategy", "enable_short"): None,
    ("strategy", "enable_extended"): None,
    ("strategy", "use_ema200_filter"): None,
    ("strategy", "ema200_na_passes"): None,
    ("strategy", "use_vwap_at_flip"): None,
    ("strategy", "use_vwap_at_break"): None,
    ("strategy", "use_ema200_dist_filter"): None,
    ("strategy", "ema200_dist_mult"): 1.0,
    ("strategy", "ema200_check_rising"): None,
    ("strategy", "use_st_proximity_filter"): None,
    ("strategy", "st_proximity_atr_mult"): 0.0,
    ("strategy", "st_proximity_na_passes"): None,
    ("strategy", "extend_candles"): 5,
    ("strategy", "entry_cutoff"): None,
    ("strategy", "force_close"): None,
    ("strategy", "target_mode"): None,
    ("strategy", "target_pts_custom"): 1.0,
    ("strategy", "target_pct"): 0.01,
    ("strategy", "target_atr_mult"): 0.1,
    ("strategy", "sl_mode"): None,
    ("strategy", "sl_pts_custom"): 1.0,
    ("strategy", "sl_pct"): 0.01,
    ("strategy", "sl_atr_mult"): 0.1,
    ("strategy", "max_sl_pts"): 1.0,
    ("strategy", "skip_first_n"): 0,
    ("execution", "dry_run_capital"): 1000.0,
    ("", "strikes_each_side"): 1,
    ("", "poll_seconds"): 5,
    ("", "max_spread_pct"): 0.1,
    ("", "min_premium"): 0.0,
    ("", "max_premium"): 10000.0,
    ("", "max_data_age_seconds"): 30,
}
ENUM_VALUES = {
    ("strategy", "target_mode"): {"auto", "custom", "percentage", "atr"},
    ("strategy", "sl_mode"): {"structural", "fixed", "percentage", "atr"},
}
TIME_KEYS = {("strategy", "entry_cutoff"), ("strategy", "force_close")}
MAX_EDITABLE = {("", "strikes_each_side"): 20, ("", "poll_seconds"): 600}


def _coerce(group, key, value, current):
    """Validate + type-cast one editable value against the current setting."""
    kk = (group, key)
    if kk not in EDITABLE:
        raise ValueError(f"{key}: not editable from the dashboard")
    if kk in TIME_KEYS:
        v = value.strip() if isinstance(value, str) else ""
        if not re.fullmatch(r"\d{2}:\d{2}", v) or not (
            0 <= int(v[:2]) <= 23 and 0 <= int(v[3:]) <= 59
        ):
            raise ValueError(f"{key}: must be a valid HH:MM time")
        return v
    if kk in ENUM_VALUES:
        if value not in ENUM_VALUES[kk]:
            raise ValueError(f"{key}: must be one of {sorted(ENUM_VALUES[kk])}")
        return value
    if isinstance(current, bool):
        if not isinstance(value, bool):
            raise ValueError(f"{key}: must be true/false")
        return value
    if isinstance(current, int) and not isinstance(current, bool):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"{key}: must be a whole number")
        iv = int(value)
        lo = EDITABLE[kk]
        if lo is not None and iv < lo:
            raise ValueError(f"{key}: must be >= {lo}")
        hi = MAX_EDITABLE.get(kk)
        if hi is not None and iv > hi:
            raise ValueError(f"{key}: must be <= {hi}")
        return iv
    if isinstance(current, (int, float)):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"{key}: must be a number")
        fv = float(value)
        lo = EDITABLE[kk]
        if lo is not None and fv < lo:
            raise ValueError(f"{key}: must be >= {lo}")
        hi = MAX_EDITABLE.get(kk)
        if hi is not None and fv > hi:
            raise ValueError(f"{key}: must be <= {hi}")
        return int(fv) if isinstance(current, int) else fv
    raise ValueError(f"{key}: unsupported current type")


# Per-index trading specs: Dhan IDX_I spot security id + strike interval.
INDEX_SPECS = {
    "NIFTY": {"spot_id": "13", "strike_interval": 50},
    "SENSEX": {"spot_id": "51", "strike_interval": 100},
}


def round_tick(px, tick):
    """Round a price to the instrument tick (fallback: 2 decimals)."""
    px = float(px)
    try:
        tick = float(tick)
    except (TypeError, ValueError):
        tick = 0.0
    if tick <= 0:
        return round(px, 2)
    return round(round(px / tick) * tick, 2)


def atm_strike(spot, interval=NIFTY_STRIKE_INTERVAL):
    """ATM = nearest strike multiple, deterministic half-up at exact midpoints."""
    return math.floor(float(spot) / interval + 0.5) * interval


class AutoExecutor:
    """Consumes Scanner signals and places/cancels/squares-off Dhan orders."""

    MAX_LOTS_CAP = 100  # sanity cap on capital-based sizing
    CAPITAL_USE = 0.95  # fraction of available funds to deploy
    SPOT_CACHE_SECONDS = 30
    LTP_CACHE_SECONDS = 5  # position marks for the dashboard (quote API: 1/sec)

    def __init__(self, scanner, trader=None, dry_run=None):
        self.s = scanner
        self.c = scanner.c
        self.db = scanner.db
        cfg = self.c.get("execution") or {}
        self.enabled = bool(cfg.get("enabled", False))
        self.dry_run = (
            bool(cfg.get("dry_run", True)) if dry_run is None else bool(dry_run)
        )
        self.index = str(cfg.get("index", "NIFTY")).upper()
        self.spot_id = str(cfg.get("spot_security_id", 13))
        self.trader = trader
        self.stop = threading.Event()
        # Only the CLI `trade` path flips this on; dashboard-triggered restarts
        # are a no-op in tests/other embedders.
        self.allow_restart = False
        self.state = self.db.get_state("auto_executor") or {
            "executed_signals": [],
            "positions": {},
            "events": [],
        }
        # Trading scope: which scanned indices may be traded. Default from
        # config; the dashboard can toggle it at runtime (persisted in state).
        saved = self.state.get("trading_indices")
        self.trading_indices = (
            {str(i).upper() for i in saved} if saved else {self.index}
        )
        # Full configured list (for the dashboard UI); the scanner itself is
        # narrowed to trading_indices so disabled indices cost zero API calls.
        self._all_symbols = [str(s).upper() for s in (self.c.get("symbols") or [])] or [
            self.index
        ]
        self._spot_cache = {}  # spot_id -> (price, monotonic ts), per index
        self._ltp_cache = {}  # (seg, sec_id) -> (price, monotonic ts)
        self._preflight = {}  # token_validity / orders_allowed / detected_ip
        self._started_at = None  # uptime anchor, set when loop() starts
        self._last_available = None  # (rupees, monotonic ts) cached for the dashboard
        self.dashboard = None
        self._lock = threading.Lock()
        self._apply_scan_scope()  # scan only enabled indices from the start

    # --- lifecycle ---------------------------------------------------------
    def loop(self):
        """Drop-in replacement for Scanner.loop() with execution hooks."""
        if self.s.mode != "live":
            raise ValueError(
                "AutoExecutor requires scanner mode=live (demo data is never executable)"
            )
        if not self.enabled:
            raise ValueError("execution.enabled is false in settings; nothing to do")
        if self.trader is None:
            raise ValueError("A DhanTrader instance is required")
        self.stop.clear()
        self.s.stop.clear()
        self._started_at = datetime.now(IST)
        self._apply_scan_scope()  # scan only enabled indices from the first cycle
        now0 = datetime.now(IST)
        self._clear_stale_positions(now0)
        self.startup_check()
        self.startup_reconcile(now0)
        if self.state["positions"] and now0.time() >= dt_time(15, 30):
            self._event(
                "ERROR",
                f"{len(self.state['positions'])} position(s) still open after market "
                "close — OPEN THE DHAN APP AND VERIFY/SQUARE OFF MANUALLY",
            )
        banner = (
            "DRY-RUN (no orders will be sent)" if self.dry_run else "LIVE — REAL MONEY"
        )
        print(
            f"[executor] Auto-trading {', '.join(sorted(self.trading_indices))} ATM | sizing: max lots from capital | {banner}",
            flush=True,
        )
        self._start_dashboard()
        try:
            while not self.stop.is_set() and not self.s.stop.is_set():
                t = time.monotonic()
                now = datetime.now(IST)
                if (
                    now.weekday() >= 5
                    or is_holiday(now.date(), ROOT)
                    or not (dt_time(9, 0) <= now.time() <= dt_time(15, 31))
                ):
                    # Outside market hours: keep the dashboard alive, spend no API quota.
                    self.stop.wait(60)
                    continue
                try:
                    self._warm_spot()
                    self.s.scan_once()
                    self.check_dry_exits(now)
                    self.process(now)
                    self.eod_check(now)
                except Exception as e:  # keep the loop alive; surface in events
                    msg = str(e)
                    if "HTTP 401" in msg or "HTTP 403" in msg or "token" in msg.lower():
                        self._event(
                            "ERROR",
                            "AUTH FAILURE — access token expired/invalid, or IP not "
                            "whitelisted. Regenerate the token at web.dhan.co "
                            "(Profile -> Trading & Data APIs) and restart.",
                        )
                    self._event("ERROR", f"{type(e).__name__}: {msg[:200]}")
                self.stop.wait(max(1, self.c["poll_seconds"] - (time.monotonic() - t)))
        finally:
            self._exit_square_off()
            self._stop_dashboard()
            try:
                self._event(
                    "INFO", "session summary: " + json.dumps(daily_summary(self.db))
                )
            except Exception:
                pass

    def shutdown(self):
        self.stop.set()

    def startup_check(self):
        """Preflight: token/profile, IP whitelist for order APIs, available capital."""
        try:
            prof = self.s.broker.profile()
            self._preflight["token_validity"] = prof.get("tokenValidity")
            self._event(
                "INFO",
                f"preflight: token OK, valid till {prof.get('tokenValidity')}, "
                f"data plan: {prof.get('dataPlan')}",
            )
        except Exception as e:
            self._event("ERROR", f"preflight: profile check FAILED: {str(e)[:140]}")
        try:
            ip = self.trader.ip_check()
            data = ip.get("data", ip) if isinstance(ip, dict) else {}
            allowed = data.get("ordersAllowed")
            self._preflight["orders_allowed"] = allowed
            self._preflight["detected_ip"] = data.get("detectedIP")
            self._event(
                "INFO",
                f"preflight: orders from this IP allowed={allowed} "
                f"(match={data.get('ipMatchStatus')}, ip={data.get('detectedIP')})",
            )
            if allowed is False:
                self._event(
                    "WARN",
                    "preflight: IP NOT whitelisted — order APIs will be REJECTED. "
                    "Whitelist your static IP in the Dhan account settings.",
                )
        except Exception as e:
            self._event("WARN", f"preflight: IP check failed: {str(e)[:120]}")
        try:
            avail = self.trader.fund_limit()
            self._last_available = (avail, time.monotonic())
            self._event("INFO", f"preflight: available capital Rs {avail:,.0f}")
        except Exception as e:
            self._event("WARN", f"preflight: fund check failed: {str(e)[:120]}")

    def _start_dashboard(self):
        cfg = self.c.get("execution") or {}
        if not cfg.get("dashboard", False):
            return
        try:
            from .dashboard import Dashboard

            self.dashboard = Dashboard(self, int(cfg.get("dashboard_port", 8767)))
            self.dashboard.start()
            self._event("INFO", f"dashboard: http://127.0.0.1:{self.dashboard.port}")
        except Exception as e:
            self._event("WARN", f"dashboard failed to start: {str(e)[:120]}")

    def _stop_dashboard(self):
        if self.dashboard:
            try:
                self.dashboard.stop()
            except Exception:
                pass
            self.dashboard = None

    def _exit_square_off(self):
        """Best-effort square-off when the process stops inside the EOD window."""
        try:
            now = datetime.now(IST)
            fclose = dt_time.fromisoformat(self.c["strategy"]["force_close"])
            if self.state["positions"] and fclose <= now.time() < dt_time(15, 30):
                for key in list(self.state["positions"]):
                    self._square_off(key, now, "EXIT_SQUARE_OFF")
        except Exception as e:
            print(f"[executor] exit square-off failed: {e}", flush=True)

    # --- signal processing ---------------------------------------------------
    def process(self, now):
        for sig in list(self.s.latest()):
            try:
                self._consider(sig, now)
            except Exception as e:
                self._event(
                    "ERROR",
                    f"consider {sig.get('id')}: {type(e).__name__}: {str(e)[:160]}",
                )

    def _consider(self, sig, now):
        if sig.get("signal_status") != "CANDIDATE":
            return
        if str(sig.get("index", "")).upper() not in self.trading_indices:
            return
        if sig["id"] in set(self.state["executed_signals"]):
            return
        outcome = self._policy_skip(sig, now)
        if outcome:
            self._mark(sig, outcome, record=True)
            return
        premium, tgt, sl = self._levels(sig)
        if isinstance(premium, str):  # premium is a skip reason when invalid
            self._mark(sig, premium, record=False)
            return
        available = self.trader.fund_limit()
        self._last_available = (available, time.monotonic())
        if self.dry_run:
            # Dry-run must exercise the full entry path even on a near-empty
            # account; size against simulated capital instead of the real balance.
            available = float(
                (self.c.get("execution") or {}).get("dry_run_capital", 200_000)
            )
        unit = int(sig["lot_size"])
        lots = int(available * self.CAPITAL_USE // (premium * unit))
        lots = max(0, min(lots, self.MAX_LOTS_CAP))
        if lots < 1:
            self._mark(
                sig, f"SKIP_INSUFFICIENT_FUNDS(avail={available:.0f})", record=False
            )
            return
        qty = lots * unit
        order_id = self._enter(sig, now, premium, tgt, sl, lots, qty)
        if order_id is None:
            return
        with self._lock:
            self.state["positions"][sig["contract"]] = {
                "signal_id": sig["id"],
                "security_id": str(sig["security_id"]),
                "segment": sig["segment"],
                "symbol": sig["symbol"],
                "order_id": order_id,
                "qty": qty,
                "lots": lots,
                "lot_size": int(sig["lot_size"]),
                "entry_estimate": premium,
                "target": tgt,
                "sl": sl,
                "opened_at": now.isoformat(),
                "dry_run": self.dry_run,
            }
            self._save()
        risk = max(0.0, premium - sl) * qty
        reward = max(0.0, tgt - premium) * qty
        self._event(
            "DRYRUN" if self.dry_run else "LIVE",
            f"{'SIMULATED ' if self.dry_run else ''}BUY {sig['symbol']} "
            f"[{sig['type']} {float(sig['strike']):.0f}, expiry {sig['expiry']}, "
            f"sec {sig['security_id']}] {lots} lot x {unit} = {qty} qty "
            f"@~Rs{premium:.2f} | TGT Rs{tgt:.2f} (+Rs{reward:,.0f}) | "
            f"SL Rs{sl:.2f} (-Rs{risk:,.0f}) | order {order_id}",
        )

    def _policy_skip(self, sig, now):
        """Skips that permanently mark the signal as handled (no retry)."""
        if self.state["positions"]:
            return "SKIP_OPEN_POSITION"
        cutoff = dt_time.fromisoformat(self.c["strategy"]["entry_cutoff"])
        fclose = dt_time.fromisoformat(self.c["strategy"]["force_close"])
        if now.time() >= cutoff:
            return "SKIP_ENTRY_CUTOFF"
        if now.time() >= fclose:
            return "SKIP_FORCE_CLOSE_PASSED"
        spec = INDEX_SPECS.get(
            str(sig.get("index", "")).upper(),
            {"spot_id": self.spot_id, "strike_interval": NIFTY_STRIKE_INTERVAL},
        )
        spot = self._get_spot(spec["spot_id"])
        atm = atm_strike(spot, spec["strike_interval"])
        if abs(float(sig["strike"]) - atm) > 1e-9:
            return f"SKIP_NOT_ATM(strike={sig['strike']},atm={atm})"
        return None

    def _levels(self, sig):
        """Returns (premium, target, sl) or a skip-reason string."""
        q = sig.get("current_quote") or {}
        premium = float(
            q.get("ask") or q.get("ltp") or sig.get("estimated_buy_price") or 0
        )
        if premium <= 0:
            return "SKIP_NO_QUOTE", 0, 0
        bid, ask = float(q.get("bid") or 0), float(q.get("ask") or 0)
        if bid > 0 and ask > bid:
            spread = 100 * (ask - bid) / ((ask + bid) / 2)
            if spread > self.c["max_spread_pct"]:
                return f"SKIP_SPREAD_WIDE({spread:.1f}%)", 0, 0
        tick = sig.get("tick_size") or 0.05
        tgt = round_tick(sig["target"], tick)
        sl = round_tick(sig["sl"], tick)
        if not (0 < sl < premium < tgt):
            return "SKIP_BAD_LEVELS(prices drifted)", 0, 0
        return premium, tgt, sl

    def _enter(self, sig, now, premium, tgt, sl, lots, qty):
        """Places the order (or simulates) and journals it. Returns order_id or None."""
        if self.dry_run:
            return "DRYRUN_" + now.strftime("%Y%m%d%H%M%S")
        try:
            resp = self.trader.super_order_buy(
                sig["security_id"],
                qty,
                tgt,
                sl,
                segment=sig.get("segment") or "NSE_FNO",
            )
        except DhanError as e:
            self._mark(sig, f"ORDER_FAILED({str(e)[:80]})", record=False)
            return None
        order_id = resp.get("orderId")
        if not order_id:
            self._mark(sig, f"ORDER_NO_ID({str(resp.get('raw'))[:80]})", record=False)
            return None
        try:
            trade_id = self.db.add_manual(
                sig["id"],
                sig["contract"],
                premium,
                lots,
                int(sig["lot_size"]),
                tgt,
                sl,
                now.isoformat(),
            )
        except Exception as e:
            # The order is LIVE at the broker; a journal failure must never
            # orphan it (tracking + EOD square-off depend on the state entry).
            trade_id = None
            self._event(
                "WARN",
                f"order {order_id} placed but journaling failed: {str(e)[:120]}",
            )
        with self._lock:
            tids = self.state.setdefault("trade_ids", {})
            if trade_id is not None:
                tids[str(order_id)] = trade_id
            if len(tids) > 300:  # trim oldest so state cannot grow unbounded
                for old in list(tids)[:-300]:
                    tids.pop(old, None)
            self._save()
        return order_id

    # --- exits ---------------------------------------------------------------
    def check_dry_exits(self, now):
        """Monitor TGT/SL on dry-run positions every cycle.

        Live positions carry broker-side Super Orders and are reconciled
        instead; dry-run entries have no broker presence, so without this they
        would sit untouched until the 15:20 force-close however far the premium
        moves. SL wins when both levels trade in one cycle (conservative) and
        the simulated fill happens at the trigger price — the same semantics as
        strategy.evaluate.
        """
        if not self.enabled or self.s.mode != "live":
            return
        for key in list(self.state["positions"]):
            with self._lock:
                pos = self.state["positions"].get(key)
            if not pos or not pos.get("dry_run"):
                continue
            ltp = self._last_price(pos)
            if ltp is None:
                continue
            try:
                sl = float(pos.get("sl") or 0)
                tgt = float(pos.get("target") or 0)
            except (TypeError, ValueError):
                continue
            if sl and ltp <= sl:
                self._square_off(key, now, "SL_HIT", exit_px=sl)
            elif tgt and ltp >= tgt:
                self._square_off(key, now, "TGT_HIT", exit_px=tgt)

    def eod_check(self, now):
        if not self.enabled or self.s.mode != "live":
            return
        fclose = dt_time.fromisoformat(self.c["strategy"]["force_close"])
        mclose = dt_time(15, 30)
        if self.state["positions"] and fclose <= now.time() < mclose:
            for key in list(self.state["positions"]):
                self._square_off(key, now, "EOD_FORCE_CLOSE")
        if not self.dry_run and self.state["positions"]:
            self._reconcile(now)

    def _square_off(self, key, now, reason, exit_px=None):
        with self._lock:
            pos = self.state["positions"].pop(key, None)
            if pos is None:
                return
            self._save()
        if pos.get("dry_run"):
            px = f" @ Rs{exit_px:.2f}" if exit_px else ""
            self._event(
                "DRYRUN", f"{reason}: simulated SELL {pos['symbol']} x{pos['qty']}{px}"
            )
        else:
            broker_qty = self._broker_qty(pos)
            qty = pos["qty"] if broker_qty is None else broker_qty
            if pos.get("order_id"):
                try:
                    self.trader.cancel_super_order(pos["order_id"])
                except DhanError as e:
                    self._event(
                        "WARN",
                        f"{reason}: cancel {pos['order_id']} failed: {str(e)[:120]}",
                    )
            if qty <= 0:
                self._event(
                    "INFO",
                    f"{reason}: {pos['symbol']} already flat at broker; no SELL sent",
                )
            else:
                try:
                    resp = self.trader.market_order(
                        "SELL",
                        pos["security_id"],
                        qty,
                        correlation_id=("dfsq" + now.strftime("%H%M%S"))[:30],
                        segment=pos.get("segment") or "NSE_FNO",
                    )
                    self._event(
                        "LIVE",
                        f"{reason}: SELL {pos['symbol']} x{qty} "
                        f"-> {resp.get('orderStatus', '?')}",
                    )
                except DhanError as e:
                    self._event(
                        "ERROR",
                        f"{reason}: SELL FAILED for {pos['symbol']}: "
                        f"{str(e)[:120]} — CHECK DHAN APP IMMEDIATELY",
                    )
        self._close_journal(pos, now)
        self._event("INFO", f"{reason}: closed {pos['symbol']} (qty {pos['qty']})")

    def _reconcile(self, now):
        """Detect broker-side exits (Super Order TGT/SL fills) and close the journal."""
        try:
            positions = self.trader.positions()
        except DhanError:
            return
        open_sids = set()
        for p in positions if isinstance(positions, list) else []:
            try:
                qty = abs(
                    int(float(p.get("netQuantity") or p.get("totalQuantity") or 0))
                )
            except (TypeError, ValueError):
                qty = 0
            if qty:
                open_sids.add(str(p.get("securityId")))
        misses = self.state.setdefault("reconcile_misses", {})
        for key in list(self.state["positions"]):
            pos = self.state["positions"][key]
            if str(pos["security_id"]) in open_sids:
                misses.pop(key, None)
                continue
            # Require two consecutive absent readings before declaring flat:
            # one glitchy positions response must not abandon a live position.
            misses[key] = misses.get(key, 0) + 1
            if misses[key] < 2:
                continue
            misses.pop(key, None)
            with self._lock:
                self.state["positions"].pop(key, None)
                self._save()
            self._close_journal(pos, now)
            self._event(
                "INFO", f"Broker-side exit detected (TGT/SL hit?): {pos['symbol']}"
            )

    def _broker_qty(self, pos):
        """Actual open qty at the broker for this position (partial-fill safe).

        Returns 0 when the broker shows no open position for it, and None when
        the positions API is unreachable (caller falls back to tracked qty).
        """
        try:
            positions = self.trader.positions()
        except DhanError:
            return None
        for p in positions if isinstance(positions, list) else []:
            if str(p.get("securityId")) == str(pos["security_id"]):
                try:
                    return abs(
                        int(float(p.get("netQuantity") or p.get("totalQuantity") or 0))
                    )
                except (TypeError, ValueError):
                    return None
        return 0

    def dashboard_state(self):
        """Read-only snapshot for the local dashboard."""
        with self._lock:
            raw_positions = list(self.state["positions"].items())
            events = list(reversed(self.state.get("events") or []))[:40]
            verdicts = dict(self.state.get("verdicts") or {})
        # Live mark + unrealized P&L per open position (cached, rate-safe).
        positions = []
        for k, p in raw_positions:
            p = dict(p, contract=k)
            ltp = self._last_price(p)
            p["last_price"] = ltp
            cached = self._ltp_cache.get(
                (p.get("segment") or "NSE_FNO", str(p.get("security_id")))
            )
            p["mark_cache_age_seconds"] = (
                round(time.monotonic() - cached[1], 1) if cached and ltp is not None else None
            )
            pnl = None
            try:
                if ltp is not None:
                    pnl = round(
                        (ltp - float(p.get("entry_estimate") or 0))
                        * float(p.get("qty") or 0),
                        2,
                    )
            except (TypeError, ValueError):
                pnl = None
            p["unrealized_pnl"] = pnl
            positions.append(p)
        scan_state = getattr(self.s, "state", None) or {}
        avail = None
        if self._last_available:
            avail = {
                "rupees": self._last_available[0],
                "age_seconds": round(time.monotonic() - self._last_available[1], 1),
            }
        client, dtoken = secrets()
        now = datetime.now(IST)
        today = now.date().isoformat()
        # Spot/ATM per index (warm-fetched each cycle during market hours).
        spots, atms = {}, {}
        for idx, spec in INDEX_SPECS.items():
            cached = self._spot_cache.get(str(spec["spot_id"]))
            spots[idx] = cached[0] if cached else None
            atms[idx] = (
                atm_strike(cached[0], spec["strike_interval"]) if cached else None
            )
        # Contract counts per index (0 before first discovery).
        contracts_by_index = {}
        for co in getattr(self.s, "contracts", None) or []:
            k = str(co.get("index", "")).upper()
            contracts_by_index[k] = contracts_by_index.get(k, 0) + 1
        # Dhan API usage today (rate-limiter counters).
        limiter = getattr(getattr(self.s, "broker", None), "limiter", None)
        try:
            api_by_cat = (
                {k: int(v) for k, v in (limiter.statistics() or {}).items()}
                if limiter
                else {}
            )
        except Exception:
            api_by_cat = {}
        market_open = (
            now.weekday() < 5
            and not is_holiday(now.date(), ROOT)
            and dt_time(9, 0) <= now.time() <= dt_time(15, 31)
        )
        # Per-signal execution verdict for the dashboard "Latest signals" table.
        executed_ids = {p.get("signal_id") for p in positions}
        try:
            traded_ids = {
                t.get("signal_id")
                for t in self.db.trades()
                if (t.get("entry_time") or "").startswith(today)
            }
        except Exception:
            traded_ids = set()

        def _remark(s):
            sid = s.get("id")
            if sid in executed_ids or sid in traded_ids:
                return "EXECUTED (DRY-RUN)" if self.dry_run else "EXECUTED (LIVE)"
            v = verdicts.get(sid)
            if v and v.get("outcome"):
                outcome = str(v["outcome"])
                if outcome.startswith("ORDER_"):
                    return "ORDER FAILED: " + outcome
                return "REJECTED: " + outcome
            if s.get("signal_status") == "HISTORICAL":
                return "NOT EXECUTED - historical signal (outside live window)"
            return "WATCHING - live candidate"

        def _is_atm(s):
            """True when the signal's strike equals the index's current ATM."""
            a = atms.get(str(s.get("index", "")).upper())
            try:
                return (
                    a is not None
                    and abs(float(s.get("strike") or 0) - float(a)) < 1e-9
                )
            except (TypeError, ValueError):
                return False

        scope = {str(i).upper() for i in self.trading_indices}

        def _fires_order(s):
            """Show only signals the engine actually trades: live CANDIDATEs on
            the current ATM of a scope-enabled index, plus anything already
            executed. Historical replays and off-ATM noise stay hidden."""
            sid = s.get("id")
            if sid and (sid in executed_ids or sid in traded_ids):
                return True
            return (
                s.get("signal_status") == "CANDIDATE"
                and str(s.get("index") or "").upper() in scope
                and _is_atm(s)
            )

        audit = []
        for sig in reversed(self.db.signals_since(today)):
            sid = sig.get("id")
            outcome = str((verdicts.get(sid) or {}).get("outcome") or "")
            if sid in executed_ids or sid in traded_ids:
                category = "Accepted"
            elif "STALE" in outcome or "EXPIRED" in outcome:
                category = "Expired"
            elif outcome:
                category = "Rejected"
            elif sig.get("signal_status") == "CANDIDATE":
                category = "Candidate"
            else:
                category = "Historical"
            audit.append({**sig, "audit_category": category, "trade_remark": _remark(sig)})

        return {
            "time": now.isoformat(),
            "mode": self.s.mode,
            "dry_run": self.dry_run,
            "client_id": client or None,
            "token_set": bool(dtoken),
            "market_open": market_open,
            "uptime_seconds": round((now - self._started_at).total_seconds())
            if self._started_at
            else None,
            "signals_today": len(self.db.signals_since(today)),
            "contracts_by_index": contracts_by_index,
            "contracts_monitored": sum(contracts_by_index.values()),
            "spots": spots,
            "atms": atms,
            "feed_connected": bool(scan_state.get("feed_connected")),
            "last_feed_packet": scan_state.get("last_feed_packet"),
            "scanner_errors": scan_state.get("last_errors_count") or 0,
            "api_by_category": api_by_cat,
            "api_calls_today": sum(api_by_cat.values()),
            "token_validity": self._preflight.get("token_validity"),
            "orders_allowed": self._preflight.get("orders_allowed"),
            "detected_ip": self._preflight.get("detected_ip"),
            "index": self.index,
            "trading_indices": sorted(self.trading_indices),
            "scan_symbols": self._all_symbols,
            "spot": self._spot_cache.get(str(self.spot_id), (None, 0))[0],
            "atm": atm_strike(self._spot_cache[str(self.spot_id)][0])
            if str(self.spot_id) in self._spot_cache
            else None,
            "available": avail,
            "open_positions": positions,
            "signal_audit": audit[:200],
            "exit_history": [t for t in self.db.trades() if t.get("exit_time")][:40],
            "today_summary": daily_summary(self.db),
            "events": events,
            "last_scan": scan_state.get("last_scan"),
            "scanning": bool(scan_state.get("scanning")),
            "poll_seconds": self.c.get("poll_seconds"),
            "processed": scan_state.get("processed") or 0,
            "fresh": scan_state.get("fresh") or 0,
            "contracts_total": scan_state.get("contracts") or 0,
            "scanner_error": scan_state.get("last_error"),
            "latest_signals": [
                {
                    **{
                        k: s.get(k)
                        for k in (
                            "id",
                            "index",
                            "symbol",
                            "expiry",
                            "security_id",
                            "strike",
                            "type",
                            "direction",
                            "signal_status",
                            "recommendation",
                            "reference_entry",
                            "target",
                            "sl",
                            "signal_time",
                        )
                    },
                    "trade_remark": _remark(s),
                    "is_atm": _is_atm(s),
                }
                # Only order-firing signals (live ATM candidates + executed),
                # newest first — the full journal stays in the DB and /week.
                for s in reversed(
                    [x for x in self.db.signals_since(today) if _fires_order(x)][-15:]
                )
            ],
        }

    def set_trading_indices(self, indices):
        """Dashboard control: change which scanned indices may be traded.

        Restricted to the configured `symbols` list; at least one must stay
        enabled. Persisted to state so the choice survives restarts.
        """
        # Use the pristine full list captured at __init__: scanner.set_symbols()
        # mutates self.c["symbols"] down to the current scan scope, so reading
        # it here would silently strip any index the user is trying to enable.
        allowed = {str(s).upper() for s in self._all_symbols} | {self.index}
        clean = {str(i).upper().strip() for i in indices} & allowed
        if not clean:
            raise ValueError(
                "At least one configured index must stay enabled: "
                + ", ".join(sorted(allowed))
            )
        with self._lock:
            self.trading_indices = clean
            self.state["trading_indices"] = sorted(clean)
            self._save()
        self._apply_scan_scope()
        self._event("INFO", "trading scope changed: " + ", ".join(sorted(clean)))
        return sorted(clean)

    def _apply_scan_scope(self):
        """Scanner fetches data ONLY for enabled indices (zero waste otherwise)."""
        setter = getattr(self.s, "set_symbols", None)
        if setter:
            try:
                setter(sorted(self.trading_indices))
            except Exception as e:  # never break trading over a scan-scope change
                self._event("WARN", f"scan scope update failed: {str(e)[:120]}")

    def settings_snapshot(self):
        """Read-only view of the settings actually in effect (dashboard /settings)."""
        c = self.c
        strat = c.get("strategy") or {}
        exe = c.get("execution") or {}
        return {
            "execution": {
                "trading indices (live, dashboard-toggleable)": sorted(
                    self.trading_indices
                ),
                "default index (config)": self.index,
                "dry_run": self.dry_run,
                "dry_run capital (Rs)": exe.get("dry_run_capital"),
                "capital utilisation %": int(self.CAPITAL_USE * 100),
                "max lots cap": self.MAX_LOTS_CAP,
                "no new entries at/after": strat.get("entry_cutoff"),
                "force square-off at": strat.get("force_close"),
                "spot security id": self.spot_id,
            },
            "strategy (Nifty/Sensex Flip 2026)": strat,
            "scanner": {
                "poll_seconds": c.get("poll_seconds"),
                "timeframe_minutes": c.get("timeframe_minutes"),
                "symbols": c.get("symbols"),
                "strikes_each_side": c.get("strikes_each_side"),
                "history_days": c.get("history_days"),
                "candle finalization delay (s)": c.get(
                    "candle_finalization_delay_seconds"
                ),
                "max spread %": c.get("max_spread_pct"),
            },
            "editable_settings": {
                group: {
                    k: (
                        self.c.get(k) if not group else (self.c.get(group) or {}).get(k)
                    )
                    for k in sorted(kk for g, kk in EDITABLE if g == group)
                }
                for group in ("", "strategy", "execution")
            },
            "note": "Editable fields save to config/dashboard_overrides.yaml "
            "and apply immediately; restart keeps them.",
        }

    def week_signals(self):
        """Journal signals from Monday of the current IST week, newest first."""
        now = datetime.now(IST)
        monday = (now - timedelta(days=now.weekday())).date().isoformat()
        rows = self.db.signals_since(monday)
        out = []
        for s in reversed(rows):
            out.append(
                {
                    "signal_time": s.get("signal_time"),
                    "status": s.get("status"),
                    "index": s.get("index"),
                    "symbol": s.get("symbol"),
                    "expiry": s.get("expiry"),
                    "security_id": s.get("security_id"),
                    "strike": s.get("strike"),
                    "type": s.get("type"),
                    "direction": s.get("direction"),
                    "reference_entry": s.get("reference_entry"),
                    "target": s.get("target"),
                    "sl": s.get("sl"),
                }
            )
        return out

    # --- dashboard-controlled settings -------------------------------------
    def apply_dashboard_edits(self, updates):
        """Validate + apply + persist settings edited on the dashboard.

        updates: {group: {key: value}} with group '' for top-level keys.
        Applied to the live config in-place (next scan uses them) and saved
        to config/dashboard_overrides.yaml (survives restarts).
        """
        from . import config as _cfg

        applied, errors = [], []
        staged = {}  # group -> {key: coerced}
        for group, kv in (updates or {}).items():
            group = str(group)
            if group not in ("", "strategy", "execution"):
                errors.append(f"{group}: unknown group")
                continue
            base = self.c if not group else (self.c.get(group) or {})
            for key, value in (kv or {}).items():
                try:
                    coerced = _coerce(group, key, value, base.get(key))
                except ValueError as e:
                    errors.append(str(e))
                    continue
                staged.setdefault(group, {})[key] = coerced
                applied.append(f"{group + '.' if group else ''}{key}={coerced}")
        if errors:
            raise ValueError("; ".join(errors))
        for group, kv in staged.items():
            if group:
                self.c.setdefault(group, {}).update(kv)
            else:
                self.c.update(kv)
            for key, value in kv.items():
                _cfg.save_override(group, key, value)
        # New settings must not be served from the per-bar evaluation cache.
        cache = getattr(self.s, "_evaluation_cache", None)
        if isinstance(cache, dict):
            cache.clear()
        # A wider/narrower strike band changes which contracts are monitored:
        # force the scanner to rediscover on its next scan instead of waiting
        # for the ~15-min chain refresh.
        if "strikes_each_side" in staged.get("", {}):
            self.s.last_discovery = None
        self._event("INFO", "settings updated from dashboard: " + ", ".join(applied))
        return applied

    # --- indicator inspector (TradingView fidelity cross-check) --------------
    def monitored_contracts(self):
        """Current contract list for the inspector dropdown."""
        out = []
        for co in getattr(self.s, "contracts", None) or []:
            out.append(
                {
                    k: co.get(k)
                    for k in (
                        "key",
                        "index",
                        "symbol",
                        "strike",
                        "type",
                        "expiry",
                        "security_id",
                        "segment",
                        "lot_size",
                    )
                }
            )
        return sorted(
            out,
            key=lambda c: (
                str(c.get("index")),
                float(c.get("strike") or 0),
                str(c.get("type")),
            ),
        )

    def inspect_contract(self, key, day=None):
        """Bar-by-bar indicator + filter table for one contract/day.

        Recomputed from the archived 1m candles with the SAME code path the
        live scanner uses (aggregate_3m -> enrich -> evaluate), so the numbers
        are exactly what produced (or rejected) signals. Filter verdicts mirror
        strategy.evaluate line-for-line.
        """
        from .indicators import enrich
        from .strategy import evaluate

        day = str(day or datetime.now(IST).date().isoformat())
        co = next(
            (
                c
                for c in (getattr(self.s, "contracts", None) or [])
                if c.get("key") == key
            ),
            None,
        )
        if co is None:
            raise ValueError("contract not monitored: " + str(key))
        day_dt = date.fromisoformat(day)
        # Same warm-up window as the live scanner (~8 trading days) so EMA50/200
        # and SuperTrend match what produced the signals — and what TradingView
        # plots — instead of restarting indicators at midnight.
        warm_start = (day_dt - timedelta(days=14)).isoformat() + "T09:15:00+05:30"
        one = self.db.candles_between(key, warm_start, day + "T15:30:00+05:30")
        if one.empty:
            raise ValueError(f"no 1m candles stored for {key} on/around {day}")
        bars = aggregate_3m(one, now=datetime.now(IST))
        if bars.empty:
            raise ValueError(f"no complete 3m bars for {key} on {day}")
        cfg = self.c["strategy"]
        d = enrich(bars, cfg)
        res = evaluate(bars, cfg, co["index"], co["tick_size"])
        sig_by_bar = {s["bar_start"]: s["setup"] for s in res["signals"]}
        rej_by_bar = {}
        for r in res["rejections"]:
            rej_by_bar.setdefault(r["time"], []).append(r["reason"])

        def ok(x):
            try:
                return math.isfinite(float(x))
            except (TypeError, ValueError):
                return False

        def num2(x):
            return round(float(x), 2) if ok(x) else None

        rows = []
        for i in range(len(d)):
            ts, r = d.index[i], d.iloc[i]
            if ts.date().isoformat() != day:
                continue
            prev = d.iloc[i - 1] if i > 0 else None
            prevdir = (
                float(prev.direction)
                if prev is not None and ok(prev.direction)
                else None
            )
            prevst = float(prev.st) if prev is not None and ok(prev.st) else None
            flip = bool(
                ok(r.direction)
                and r.direction < 0
                and not (prevdir is not None and prevdir < 0)
            )
            e50 = bool(ok(r.close) and ok(r.ema50) and r.close > r.ema50)
            vwap_ok = (
                True
                if not cfg["use_vwap_at_flip"]
                else bool(ok(r.close) and ok(r.vwap) and r.close > r.vwap)
            )
            if not cfg["use_ema200_filter"]:
                e200_ok = None
            elif not ok(r.ema200):
                e200_ok = bool(cfg["ema200_na_passes"])
            else:
                e200_ok = bool(r.close > r.ema200)
            # ST-proximity verdict, mirroring strategy.py:94-98
            if not cfg["use_st_proximity_filter"]:
                stpx_ok = None
            else:
                gap = (
                    abs(float(r.ema200) - prevst)
                    if (
                        ok(r.ema200)
                        and prevst is not None
                        and prevdir is not None
                        and prevdir > 0
                    )
                    else None
                )
                stmin = (
                    float(r.atr) * cfg["st_proximity_atr_mult"] if ok(r.atr) else None
                )
                if gap is None:
                    stpx_ok = bool(cfg["st_proximity_na_passes"])
                elif not (ok(r.ema200) and r.ema200 > r.high):
                    stpx_ok = True
                elif stmin is not None and gap >= stmin:
                    stpx_ok = True
                else:
                    stpx_ok = False
            rows.append(
                {
                    "t": ts.strftime("%H:%M"),
                    "o": num2(r.open),
                    "h": num2(r.high),
                    "l": num2(r.low),
                    "c": num2(r.close),
                    "v": int(r.volume) if ok(r.volume) else 0,
                    "ema50": num2(r.ema50),
                    "ema200": num2(r.ema200),
                    "vwap": num2(r.vwap),
                    "atr": num2(r.atr),
                    "st": num2(r.st),
                    "dir": (
                        1
                        if ok(r.direction) and r.direction > 0
                        else (-1 if ok(r.direction) and r.direction < 0 else None)
                    ),
                    "flip": flip,
                    "e50": e50,
                    "vwapok": vwap_ok,
                    "e200": e200_ok,
                    "stpx": stpx_ok,
                    "signal": sig_by_bar.get(ts.isoformat()),
                    "reject": "; ".join(rej_by_bar.get(ts.isoformat(), [])) or None,
                }
            )
        return {
            "contract": {
                k: co.get(k)
                for k in (
                    "key",
                    "index",
                    "symbol",
                    "strike",
                    "type",
                    "expiry",
                    "security_id",
                    "segment",
                    "lot_size",
                    "tick_size",
                )
            },
            "date": day,
            "config": {
                k: cfg.get(k)
                for k in (
                    "factor",
                    "atr_period",
                    "ema50_length",
                    "ema200_length",
                    "use_ema200_filter",
                    "use_vwap_at_flip",
                    "use_st_proximity_filter",
                    "st_proximity_atr_mult",
                    "skip_first_n",
                    "extend_candles",
                    "enable_long",
                    "enable_short",
                )
            },
            "bars": rows,
        }

    def save_credentials(
        self,
        client_id=None,
        token=None,
        validate=True,
        restart=True,
        env_path=None,
    ):
        """Save Dhan client id/token from the dashboard.

        Optionally validates against Dhan first (a failed validation warns but
        still saves, same policy as the `token` CLI), updates this process's
        environment, persists to .env (0600) and restarts the engine in place.
        Empty fields are left untouched.
        """
        from . import config as _cfg

        client_id = str(client_id or "").strip()
        token = str(token or "").strip()
        warning = None
        if validate and (client_id or token):
            cur_client, cur_token = secrets()
            try:
                from .dhan import DhanReadOnly

                DhanReadOnly(client_id or cur_client, token or cur_token).profile()
            except Exception as e:
                warning = f"validation failed ({str(e)[:140]}) — saved anyway"
        _cfg.save_credentials_to_env(
            Path(env_path) if env_path else _cfg.ROOT / ".env",
            client_id=client_id or None,
            token=token or None,
        )
        if client_id:
            os.environ["DHAN_CLIENT_ID"] = client_id
        if token:
            os.environ["DHAN_ACCESS_TOKEN"] = token
        self._event(
            "INFO",
            "Dhan credentials updated from dashboard"
            + (f": {warning}" if warning else ""),
        )
        restarting = self.schedule_restart() if restart else False
        return {
            "saved": [k for k, v in (("client_id", client_id), ("token", token)) if v],
            "warning": warning,
            "restarting": restarting,
        }

    def schedule_restart(self, delay=2.0):
        """Re-exec this process in place after a short delay.

        Keeps the same PID, so a systemd service identity survives; the flock
        on data/scanner.lock is released when the fd closes across exec.
        No-op (returns False) unless allow_restart was set by the CLI.
        """
        if not getattr(self, "allow_restart", False):
            return False

        def _go():
            try:
                self.stop.set()  # let scan/feed threads unwind first
                time.sleep(2.0)
                os.execv(
                    sys.executable,
                    [sys.executable, "-m", "dhanflip"] + sys.argv[1:],
                )
            except Exception:
                pass

        timer = threading.Timer(delay, _go)
        timer.daemon = True  # py3.14 removed Timer(daemon=...); set the attribute instead
        timer.start()
        self._event("INFO", "engine restart scheduled (credentials updated)")
        return True

    def set_dry_run(self, value, confirm=None):
        """Toggle DRY-RUN/LIVE. Going LIVE requires confirm='LIVE' (typed)."""
        value = bool(value)
        if not value and str(confirm or "").strip().upper() != "LIVE":
            raise ValueError("switching to LIVE requires typing LIVE to confirm")
        from . import config as _cfg

        self.dry_run = value
        _cfg.save_override("execution", "dry_run", value)
        self._event(
            "WARN" if not value else "INFO",
            "*** MODE SWITCHED TO LIVE — REAL MONEY ***"
            if not value
            else "mode switched to DRY-RUN",
        )
        return self.dry_run

    def _fill_info(self, pos):
        """Actual BUY/SELL fills for this contract from the Dhan trade book.

        Returns (buy_avg, buy_qty, sell_avg, sell_qty) — zeros where absent —
        or None when the trade book is unreachable. Note: fills from ANY trade
        on the same security id today are aggregated (manual trades on the
        same contract would be included).
        """
        try:
            rows = self.trader.trades()
        except DhanError:
            return None
        bq = bval = sq = sval = 0.0
        for t in rows if isinstance(rows, list) else []:
            if str(t.get("securityId")) != str(pos["security_id"]):
                continue
            try:
                qty = float(t.get("tradedQuantity") or 0)
                price = float(t.get("tradedPrice") or 0)
            except (TypeError, ValueError):
                continue
            side = str(t.get("transactionType") or "").upper()
            if side == "BUY":
                bq += qty
                bval += qty * price
            elif side == "SELL":
                sq += qty
                sval += qty * price
        return (bval / bq if bq else 0.0, bq, sval / sq if sq else 0.0, sq)

    def _close_journal(self, pos, now):
        trade_id = pos.get("trade_id") or self.state.get("trade_ids", {}).get(
            str(pos.get("order_id"))
        )
        if not trade_id:
            return
        px = self._last_price(pos) or pos.get("entry_estimate")
        if not pos.get("dry_run"):
            # Correct the journal with actual broker fills when available.
            try:
                fills = self._fill_info(pos)
            except Exception:
                fills = None
            if fills:
                buy_avg, buy_qty, sell_avg, _sq = fills
                unit = int(pos.get("lot_size") or 0)
                try:
                    self.db.update_fill(
                        int(trade_id),
                        entry=buy_avg or None,
                        lots=(int(buy_qty // unit) if unit and buy_qty else None),
                    )
                except Exception:
                    pass
                if sell_avg:
                    px = sell_avg
        try:
            self.db.exit_manual(int(trade_id), float(px), now.isoformat())
        except (ValueError, TypeError):
            pass

    def _clear_stale_positions(self, now):
        """Intraday positions cannot survive overnight; drop stale state entries.

        Without this, a position left in the DB by yesterday's run (dry-run or
        crash) would block every new entry for the rest of today.
        """
        today = now.date().isoformat()
        stale = [
            k
            for k, p in self.state["positions"].items()
            if not (p.get("opened_at") or "").startswith(today)
        ]
        for k in stale:
            pos = self.state["positions"].pop(k)
            self._event(
                "WARN",
                f"dropped stale position from {pos.get('opened_at', '?')}: "
                f"{pos.get('symbol', '?')} — verify in Dhan app",
            )
        if stale:
            self._save()

    def startup_reconcile(self, now):
        """After a crash/restart: adopt broker-open positions, close vanished ones."""
        if self.dry_run or not self.state["positions"]:
            return
        try:
            positions = self.trader.positions()
        except DhanError as e:
            self._event("WARN", f"startup reconcile skipped: {str(e)[:120]}")
            return
        open_sids = {
            str(p.get("securityId")) for p in positions if isinstance(positions, list)
        }
        for key in list(self.state["positions"]):
            pos = self.state["positions"][key]
            if str(pos["security_id"]) not in open_sids:
                self.state["positions"].pop(key)
                self._close_journal(pos, now)
                self._event(
                    "INFO",
                    f"startup: {pos['symbol']} no longer open at broker; journal closed",
                )
        self._save()

    # --- helpers ---------------------------------------------------------------
    def _warm_spot(self):
        """Keep spot prices fresh for the dashboard even with no signals.

        One quote call per enabled index per cycle (30s cache); failures are
        silent — the dashboard simply shows the last known value or '-'.
        """
        for idx in sorted(self.trading_indices):
            spec = INDEX_SPECS.get(idx)
            if not spec:
                continue
            try:
                self._get_spot(spec["spot_id"])
            except Exception:
                pass

    def _get_spot(self, spot_id=None):
        spot_id = str(spot_id or self.spot_id)
        now = time.monotonic()
        cached = self._spot_cache.get(spot_id)
        if cached and now - cached[1] < self.SPOT_CACHE_SECONDS:
            return cached[0]
        q = self.s.broker.quote({"IDX_I": [int(spot_id)]}) or {}
        idx = q.get("IDX_I") or {}
        item = idx.get(spot_id) or idx.get(int(spot_id)) or {}
        lp = item.get("last_price")
        if not lp:
            raise DhanError("Spot quote has no last_price")
        self._spot_cache[spot_id] = (float(lp), now)
        return self._spot_cache[spot_id][0]

    def _last_price(self, pos):
        seg = pos.get("segment") or "NSE_FNO"
        sid = str(pos.get("security_id"))
        ck = (seg, sid)
        now_mono = time.monotonic()
        cached = self._ltp_cache.get(ck)
        if cached and now_mono - cached[1] < self.LTP_CACHE_SECONDS:
            return cached[0]
        price = None
        try:
            if self.s.feed:
                snap = self.s.feed.snapshot(seg, sid) or {}
                if snap.get("ltp"):
                    price = float(snap["ltp"])
        except Exception:
            pass
        if price is None:
            try:
                q = self.s.broker.quote({seg: [int(sid)]}) or {}
                item = (q.get(seg) or {}).get(sid) or {}
                if item.get("last_price"):
                    price = float(item["last_price"])
            except DhanError:
                pass
        if price is not None:
            self._ltp_cache[ck] = (price, now_mono)
        return price

    def _mark(self, sig, outcome, record=False, extra=None):
        with self._lock:
            ev = {
                "time": datetime.now(IST).isoformat(),
                "signal": sig.get("id"),
                "outcome": outcome,
            }
            if extra:
                ev.update(extra)
            self.state["events"] = (self.state.get("events") or [])[-99:] + [ev]
            sid = sig.get("id")
            if sid and sid != "-":
                # Durable per-signal verdict for the dashboard remark column.
                verdicts = self.state.setdefault("verdicts", {})
                verdicts[sid] = {"outcome": outcome, "time": ev["time"]}
                if len(verdicts) > 400:
                    for old in list(verdicts)[:-400]:
                        verdicts.pop(old, None)
            if record:
                done = self.state.setdefault("executed_signals", [])
                if sig.get("id") not in done:
                    done.append(sig["id"])
                    del done[:-300]
            self._save()

    def _save(self):
        try:
            self.db.set_state("auto_executor", self.state)
        except Exception as e:
            print(f"[executor] state save failed: {e}", flush=True)

    def _event(self, level, msg):
        print(f"[executor:{level}] {msg}", flush=True)
        self._mark({"id": "-"}, msg, record=False, extra={"level": level})


def daily_summary(db, day=None):
    """Journal-based stats for one IST date (realized P&L on closed trades)."""
    day = day or datetime.now(IST).date()
    trades = [
        t
        for t in db.trades()
        if (t.get("entry_time") or "").startswith(day.isoformat())
    ]
    closed = [t for t in trades if t.get("exit_time")]
    pnl = round(
        sum(
            (float(t["exit_price"]) - float(t["entry"]))
            * int(t["lot_size"])
            * int(t["lots"])
            for t in closed
        ),
        2,
    )
    state = db.get_state("auto_executor") or {}
    events = [
        e
        for e in state.get("events", [])
        if (e.get("time") or "").startswith(day.isoformat())
    ]
    return {
        "date": day.isoformat(),
        "trades": len(trades),
        "closed": len(closed),
        "open": len(trades) - len(closed),
        "realized_pnl_journal_inr": pnl,
        "pnl_note": "journal estimate — exits recorded at mark price, not fill price",
        "events_today": len(events),
    }
