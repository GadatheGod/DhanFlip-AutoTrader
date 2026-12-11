"""Offline unit tests for the auto executor: gates, sizing, lifecycle, EOD."""

import json
import threading
from datetime import date, datetime

import pytest

from dhanflip.bars import IST
from dhanflip.executor import AutoExecutor, atm_strike, daily_summary, round_tick
from dhanflip.store import Store

SPOT = 26000.0  # => ATM strike 26000


class FakeTrader:
    def __init__(self, available=100000.0):
        self.available = available
        self.orders = []
        self.cancels = []
        self.sells = []
        self.broker_positions = []
        self.trade_rows = []

    def super_order_buy(self, security_id, quantity, target, sl, segment="NSE_FNO"):
        self.orders.append((str(security_id), int(quantity), target, sl, segment))
        return {
            "orderId": f"ORD{len(self.orders)}",
            "orderStatus": "PENDING",
            "raw": {},
        }

    def cancel_super_order(self, order_id):
        self.cancels.append(order_id)
        return {}

    def market_order(
        self,
        transaction_type,
        security_id,
        quantity,
        correlation_id="x",
        segment="NSE_FNO",
    ):
        self.sells.append((transaction_type, str(security_id), int(quantity), segment))
        return {"orderId": "SELL1", "orderStatus": "PENDING"}

    def positions(self):
        return self.broker_positions

    def trades(self):
        return self.trade_rows

    def fund_limit(self):
        return self.available


class FakeBroker:
    def __init__(self):
        self.ltp = {}  # option security_id -> last price (for _last_price fallback)

    def quote(self, segments):
        if "IDX_I" in segments:
            return {
                "IDX_I": {"13": {"last_price": SPOT}, "51": {"last_price": 84437.0}}
            }
        out = {}
        for seg, ids in (segments or {}).items():
            d = {
                str(sid): {"last_price": self.ltp[str(sid)]}
                for sid in ids
                if str(sid) in self.ltp
            }
            if d:
                out[seg] = d
        return out


class FakeScanner:
    mode = "live"

    def __init__(self, db, signals=None, dry_run=True):
        self.c = {
            "poll_seconds": 1,
            "max_spread_pct": 3.0,
            "strikes_each_side": 2,
            "last_discovery": None,
            "strategy": {
                "entry_cutoff": "15:00",
                "force_close": "15:20",
                "factor": 4.0,
                "atr_period": 10,
                "use_ema200_filter": False,
                "target_mode": "auto",
                # full set required by enrich()/evaluate()/inspect
                "ema50_length": 50,
                "ema200_length": 200,
                "ema200_na_passes": True,
                "use_vwap_at_flip": True,
                "use_vwap_at_break": True,
                "use_st_proximity_filter": True,
                "st_proximity_atr_mult": 1.5,
                "st_proximity_na_passes": True,
                "use_ema200_dist_filter": False,
                "ema200_dist_mult": 2.0,
                "ema200_check_rising": True,
                "extend_candles": 15,
                "skip_first_n": 1,
                "vcb_length": 21,
                "use_vol_filter": False,
                "use_green_vol_filter": False,
                "green_vol_multiplier": 1.0,
                "use_red_vol_filter": False,
                "red_vol_multiplier": 1.0,
                "enable_long": True,
                "enable_short": False,
                "target_pts_custom": 20,
                "target_pct": 0.10,
                "target_atr_mult": 1.5,
                "sl_mode": "structural",
                "sl_pts_custom": 10,
                "sl_pct": 0.05,
                "sl_atr_mult": 0.8,
                "max_sl_pts": 40,
            },
            "execution": {"enabled": True, "dry_run": dry_run, "index": "NIFTY"},
            "symbols": ["NIFTY", "SENSEX"],
        }
        self.db = db
        self._signals = signals or []
        self.feed = None
        self.broker = FakeBroker()
        self.stop = threading.Event()
        self.symbol_calls = None

    def set_symbols(self, symbols):
        self.symbol_calls = [str(s).upper() for s in symbols]
        return True

    def latest(self):
        return list(self._signals)

    def scan_once(self):
        return {}


def make_signal(**over):
    sig = {
        "id": "NSE_FNO:35028:NIFTY:2026-12-09T10:00:00+05:30:LONG:PRIMARY",
        "index": "NIFTY",
        "signal_status": "CANDIDATE",
        "contract": "NSE_FNO:35028",
        "security_id": "35028",
        "segment": "NSE_FNO",
        "strike": 26000.0,
        "type": "CE",
        "lot_size": 65,
        "tick_size": 0.05,
        "symbol": "NIFTY 26000 CE",
        "expiry": "2026-12-15",
        "direction": "LONG",
        "reference_entry": 120.0,
        "target": 140.0,
        "sl": 100.0,
        "current_quote": {"ltp": 120.0, "bid": 119.9, "ask": 120.1, "received_at": "x"},
        "estimated_buy_price": 120.1,
    }
    sig.update(over)
    return sig


def make_executor(tmp_path, trader, signals, dry_run=True):
    db = Store(tmp_path / "test.sqlite")
    scanner = FakeScanner(db, signals, dry_run)
    return AutoExecutor(scanner, trader, dry_run=dry_run), db


def t(hour, minute, second=0):
    return datetime(2026, 12, 9, hour, minute, second, tzinfo=IST)


def test_round_tick():
    assert round_tick(120.03, 0.05) == 120.05
    assert round_tick(120.02, 0.05) == 120.0
    assert round_tick(10.126, None) == 10.13


def test_dry_run_entry_simulates_only(tmp_path):
    trader = FakeTrader()
    exe, db = make_executor(tmp_path, trader, [make_signal()], dry_run=True)
    exe.process(t(10, 5))
    state = db.get_state("auto_executor")
    assert len(trader.orders) == 0
    assert "NSE_FNO:35028" in state["positions"]
    assert state["positions"]["NSE_FNO:35028"]["dry_run"] is True
    assert db.count_open() == 0  # dry run never journals


def test_live_entry_sizes_from_capital(tmp_path):
    # available 100000 * 0.95 / (120.1 * 65) = 12.17 -> 12 lots
    trader = FakeTrader(available=100000.0)
    exe, db = make_executor(tmp_path, trader, [make_signal()], dry_run=False)
    exe.process(t(10, 5))
    assert len(trader.orders) == 1
    sid, qty, tgt, sl, seg = trader.orders[0]
    assert (sid, qty, tgt, sl) == ("35028", 12 * 65, 140.0, 100.0)
    assert db.count_open() == 1  # journaled


def test_not_atm_is_skipped_and_recorded(tmp_path):
    trader = FakeTrader()
    sig = make_signal(strike=26050.0)
    exe, db = make_executor(tmp_path, trader, [sig], dry_run=False)
    exe.process(t(10, 5))
    state = db.get_state("auto_executor")
    assert trader.orders == []
    assert sig["id"] in state["executed_signals"]
    assert any("SKIP_NOT_ATM" in e["outcome"] for e in state["events"])


def test_cutoff_blocks_entry(tmp_path):
    trader = FakeTrader()
    exe, db = make_executor(tmp_path, trader, [make_signal()], dry_run=False)
    exe.process(t(15, 5))
    state = db.get_state("auto_executor")
    assert trader.orders == []
    assert any("SKIP_ENTRY_CUTOFF" in e["outcome"] for e in state["events"])


def test_one_position_at_a_time(tmp_path):
    trader = FakeTrader()
    sigs = [
        make_signal(),
        make_signal(id="other", contract="NSE_FNO:35029", security_id="35029"),
    ]
    exe, db = make_executor(tmp_path, trader, sigs, dry_run=False)
    exe.process(t(10, 5))
    assert len(trader.orders) == 1
    state = db.get_state("auto_executor")
    assert any("SKIP_OPEN_POSITION" in e["outcome"] for e in state["events"])


def test_insufficient_funds_is_retryable(tmp_path):
    trader = FakeTrader(available=1000.0)  # < 1 lot (120.1 * 65 = 7806.5)
    sig = make_signal()
    exe, db = make_executor(tmp_path, trader, [sig], dry_run=False)
    exe.process(t(10, 5))
    state = db.get_state("auto_executor")
    assert trader.orders == []
    assert sig["id"] not in state["executed_signals"]  # transient: may retry
    assert any("SKIP_INSUFFICIENT_FUNDS" in e["outcome"] for e in state["events"])


def test_eod_square_off_cancels_and_sells(tmp_path):
    trader = FakeTrader()
    exe, db = make_executor(tmp_path, trader, [make_signal()], dry_run=False)
    exe.process(t(10, 5))
    assert len(trader.orders) == 1
    trader.broker_positions = [{"securityId": "35028", "netQuantity": 12 * 65}]
    exe.eod_check(t(15, 21))
    assert trader.cancels == ["ORD1"]
    assert trader.sells == [("SELL", "35028", 12 * 65, "NSE_FNO")]
    assert db.count_open() == 0
    assert db.get_state("auto_executor")["positions"] == {}


def test_eod_partial_fill_sells_broker_qty(tmp_path):
    trader = FakeTrader()
    exe, db = make_executor(tmp_path, trader, [make_signal()], dry_run=False)
    exe.process(t(10, 5))
    assert len(trader.orders) == 1  # 780 tracked
    trader.broker_positions = [
        {"securityId": "35028", "netQuantity": 65}
    ]  # partial fill
    exe.eod_check(t(15, 21))
    assert trader.sells == [("SELL", "35028", 65, "NSE_FNO")]  # sells actual broker qty
    assert db.count_open() == 0


def test_eod_flat_at_broker_skips_sell(tmp_path):
    trader = FakeTrader()
    exe, db = make_executor(tmp_path, trader, [make_signal()], dry_run=False)
    exe.process(t(10, 5))
    trader.broker_positions = []  # broker already closed it (TGT/SL hit)
    exe.eod_check(t(15, 21))
    assert trader.sells == []
    assert trader.cancels == ["ORD1"]
    assert db.count_open() == 0


def test_daily_summary_pnl(tmp_path):
    db = Store(tmp_path / "s.sqlite")
    entry_at = datetime(2026, 12, 9, 10, 0, tzinfo=IST).isoformat()
    exit_at = datetime(2026, 12, 9, 11, 0, tzinfo=IST).isoformat()
    tid = db.add_manual("sig1", "NSE_FNO:35028", 100.0, 2, 65, 120.0, 80.0, entry_at)
    db.exit_manual(tid, 110.0, exit_at)
    s = daily_summary(db, day=date(2026, 12, 9))
    assert s["trades"] == 1 and s["closed"] == 1 and s["open"] == 0
    assert s["realized_pnl_journal_inr"] == round((110.0 - 100.0) * 65 * 2, 2)


def test_dashboard_state_and_http(tmp_path):
    import requests

    from dhanflip.dashboard import Dashboard

    trader = FakeTrader(available=50000.0)
    exe, db = make_executor(tmp_path, trader, [make_signal()], dry_run=True)
    exe.process(t(10, 5))
    st = exe.dashboard_state()
    assert st["dry_run"] is True and st["index"] == "NIFTY"
    assert len(st["open_positions"]) == 1
    assert st["today_summary"]["trades"] == 0  # dry run never journals

    dash = Dashboard(exe, port=0)  # ephemeral port
    dash.start()
    try:
        r = requests.get(f"http://127.0.0.1:{dash.port}/api/state", timeout=5)
        assert r.status_code == 200
        assert r.json()["index"] == "NIFTY"
        r2 = requests.get(f"http://127.0.0.1:{dash.port}/", timeout=5)
        assert r2.status_code == 200 and "DhanFlip" in r2.text
        r3 = requests.get(f"http://127.0.0.1:{dash.port}/nope", timeout=5)
        assert r3.status_code == 404
        r4 = requests.get(f"http://127.0.0.1:{dash.port}/settings", timeout=5)
        assert r4.status_code == 200 and "Settings" in r4.text
        r5 = requests.get(f"http://127.0.0.1:{dash.port}/api/settings", timeout=5)
        assert r5.status_code == 200
        js = r5.json()
        assert js["execution"]["default index (config)"] == "NIFTY"
        assert js["strategy (Nifty/Sensex Flip 2026)"]["entry_cutoff"] == "15:00"
        assert js["execution"]["no new entries at/after"] == "15:00"
    finally:
        dash.stop()


def test_trading_scope_toggle(tmp_path):
    import requests

    from dhanflip.dashboard import Dashboard

    trader = FakeTrader(available=50000.0)
    sensex_sig = make_signal(
        index="SENSEX", symbol="SENSEX 845 DEC 26 84400 PUT", type="PE", strike=84400.0
    )
    exe, db = make_executor(tmp_path, trader, [sensex_sig], dry_run=True)
    assert exe.trading_indices == {"NIFTY"}

    # SENSEX signal ignored while only NIFTY enabled
    exe.process(t(10, 5))
    assert not exe.state["positions"], "SENSEX must not trade while disabled"

    # scan scope follows trading scope: disabled indices are not fetched
    assert exe.s.symbol_calls == ["NIFTY"]

    # enable SENSEX via setter -> it trades
    out = exe.set_trading_indices(["NIFTY", "SENSEX"])
    assert out == ["NIFTY", "SENSEX"]
    assert exe.s.symbol_calls == ["NIFTY", "SENSEX"]
    exe.process(t(10, 5))
    assert exe.state["positions"], "SENSEX should trade once enabled"

    # unknown indices are dropped; rejection only when nothing valid remains
    assert exe.set_trading_indices(["NIFTY", "BNF"]) == ["NIFTY"]
    with pytest.raises(ValueError):
        exe.set_trading_indices(["BNF"])

    # HTTP endpoint
    dash = Dashboard(exe, port=0)
    dash.start()
    try:
        r = requests.post(
            f"http://127.0.0.1:{dash.port}/api/indices",
            json={"indices": ["NIFTY"]},
            timeout=5,
        )
        assert r.status_code == 200 and r.json() == {"ok": True, "indices": ["NIFTY"]}
        r2 = requests.post(
            f"http://127.0.0.1:{dash.port}/api/indices",
            json={"indices": []},
            timeout=5,
        )
        assert r2.status_code == 400 and r2.json()["ok"] is False
        r3 = requests.post(f"http://127.0.0.1:{dash.port}/api/nope", json={}, timeout=5)
        assert r3.status_code == 404
    finally:
        dash.stop()


def test_dashboard_settings_edit_http(tmp_path, monkeypatch):
    import requests

    import dhanflip.config as cfg
    from dhanflip.dashboard import Dashboard

    monkeypatch.setattr(cfg, "OVERRIDES_PATH", tmp_path / "ov.yaml")
    trader = FakeTrader(available=50000.0)
    exe, db = make_executor(tmp_path, trader, [make_signal()], dry_run=True)
    dash = Dashboard(exe, port=0)
    dash.start()
    base = f"http://127.0.0.1:{dash.port}"
    try:
        r = requests.post(
            f"{base}/api/settings",
            json={"settings": {"strategy": {"factor": 3.5, "use_ema200_filter": True}}},
            timeout=5,
        )
        assert r.status_code == 200 and r.json()["ok"]
        assert exe.c["strategy"]["factor"] == 3.5  # applied live
        assert exe.c["strategy"]["use_ema200_filter"] is True
        assert "factor" in (tmp_path / "ov.yaml").read_text()  # persisted

        # strike band: applied, persisted, forces scanner rediscovery, bounded
        exe.s.last_discovery = "SENTINEL"
        r5 = requests.post(
            f"{base}/api/settings",
            json={"settings": {"": {"strikes_each_side": 3}}},
            timeout=5,
        )
        assert r5.status_code == 200 and r5.json()["ok"]
        assert exe.c["strikes_each_side"] == 3
        assert exe.s.last_discovery is None  # rediscovery forced
        r6 = requests.post(
            f"{base}/api/settings",
            json={"settings": {"": {"strikes_each_side": 21}}},
            timeout=5,
        )
        assert r6.status_code == 400 and "<= 20" in r6.json()["error"]
        assert exe.c["strikes_each_side"] == 3  # unchanged by the bad edit

        # unknown key rejected
        r2 = requests.post(
            f"{base}/api/settings",
            json={"settings": {"strategy": {"nope": 1}}},
            timeout=5,
        )
        assert r2.status_code == 400 and "not editable" in r2.json()["error"]
        # wrong type + bad time + below-min all rejected
        for bad in (
            {"strategy": {"factor": "abc"}},
            {"strategy": {"entry_cutoff": "25:00"}},
            {"strategy": {"atr_period": 0}},
            {"strategy": {"target_mode": "magic"}},
        ):
            r3 = requests.post(
                f"{base}/api/settings", json={"settings": bad}, timeout=5
            )
            assert r3.status_code == 400, bad
        assert exe.c["strategy"]["factor"] == 3.5  # unchanged by failures
        # dry_run NOT editable through this endpoint
        r4 = requests.post(
            f"{base}/api/settings",
            json={"settings": {"execution": {"dry_run": False}}},
            timeout=5,
        )
        assert r4.status_code == 400
        assert exe.dry_run is True
    finally:
        dash.stop()


def test_dry_run_toggle_http_and_confirm(tmp_path, monkeypatch):
    import requests

    import dhanflip.config as cfg
    from dhanflip.dashboard import Dashboard

    monkeypatch.setattr(cfg, "OVERRIDES_PATH", tmp_path / "ov.yaml")
    trader = FakeTrader(available=50000.0)
    exe, db = make_executor(tmp_path, trader, [make_signal()], dry_run=True)
    dash = Dashboard(exe, port=0)
    dash.start()
    base = f"http://127.0.0.1:{dash.port}"
    try:
        # going LIVE without typed confirmation is refused
        r = requests.post(f"{base}/api/dry_run", json={"dry_run": False}, timeout=5)
        assert r.status_code == 400 and "LIVE" in r.json()["error"]
        assert exe.dry_run is True
        # with confirmation it switches
        r2 = requests.post(
            f"{base}/api/dry_run", json={"dry_run": False, "confirm": "LIVE"}, timeout=5
        )
        assert r2.status_code == 200 and r2.json()["dry_run"] is False
        assert exe.dry_run is False
        assert "dry_run: false" in (tmp_path / "ov.yaml").read_text()
        # switching back needs no confirmation
        r3 = requests.post(f"{base}/api/dry_run", json={"dry_run": True}, timeout=5)
        assert r3.status_code == 200 and exe.dry_run is True
    finally:
        dash.stop()


def test_credentials_saved_restart_opt_in(tmp_path, monkeypatch):
    import os

    import requests

    import dhanflip.config as cfg
    from dhanflip.dashboard import Dashboard

    monkeypatch.setattr(cfg, "ROOT", tmp_path)
    monkeypatch.setenv("DHAN_CLIENT_ID", "")
    monkeypatch.setenv("DHAN_ACCESS_TOKEN", "")
    (tmp_path / ".env").write_text("FOO=bar\n")

    trader = FakeTrader()
    exe, db = make_executor(tmp_path, trader, [], dry_run=True)
    dash = Dashboard(exe, port=0)
    dash.start()
    base = f"http://127.0.0.1:{dash.port}"
    try:
        r = requests.post(
            f"{base}/api/credentials",
            json={"client_id": "D123", "token": "SECRET-TOK", "validate": False},
            timeout=5,
        )
        j = r.json()
        assert r.status_code == 200 and j["ok"]
        assert j["saved"] == ["client_id", "token"]
        assert j["warning"] is None
        assert j["restarting"] is False  # allow_restart is only set by the CLI
        env = (tmp_path / ".env").read_text()
        assert "FOO=bar" in env  # other lines preserved
        assert "DHAN_CLIENT_ID=D123" in env
        assert "DHAN_ACCESS_TOKEN=SECRET-TOK" in env
        assert (tmp_path / ".env").stat().st_mode & 0o077 == 0  # 0600
        assert os.environ["DHAN_CLIENT_ID"] == "D123"  # live env updated
        assert os.environ["DHAN_ACCESS_TOKEN"] == "SECRET-TOK"
        assert "SECRET-TOK" not in r.text  # token never echoed back
        # empty payload rejected
        r2 = requests.post(f"{base}/api/credentials", json={}, timeout=5)
        assert r2.status_code == 400
        # GET prefills the dashboard form from .env/env (Host-guarded)
        r3 = requests.get(f"{base}/api/credentials", timeout=5)
        assert r3.status_code == 200
        assert r3.json()["client_id"] == "D123" and r3.json()["token"] == "SECRET-TOK"
        # state exposes connection status without the token itself
        st = requests.get(f"{base}/api/state", timeout=5).json()
        assert st["client_id"] == "D123" and st["token_set"] is True
        assert "SECRET-TOK" not in json.dumps(st)
        # pipeline status fields exist (safe defaults with a bare scanner)
        assert st["scanning"] is False and st["processed"] == 0
        assert "signals_today" in st and "spots" in st and "api_by_category" in st
    finally:
        dash.stop()


def test_credentials_validation_failure_still_saves_with_warning(tmp_path, monkeypatch):
    import requests

    import dhanflip.config as cfg
    import dhanflip.dhan as dhan_mod
    from dhanflip.dashboard import Dashboard

    monkeypatch.setattr(cfg, "ROOT", tmp_path)
    monkeypatch.setenv("DHAN_CLIENT_ID", "C1")
    monkeypatch.setenv("DHAN_ACCESS_TOKEN", "OLD")
    (tmp_path / ".env").write_text("DHAN_CLIENT_ID=C1\nDHAN_ACCESS_TOKEN=OLD\n")

    class BadClient:
        def __init__(self, c, t):
            raise RuntimeError("ip not whitelisted")

    monkeypatch.setattr(dhan_mod, "DhanReadOnly", BadClient)
    trader = FakeTrader()
    exe, db = make_executor(tmp_path, trader, [], dry_run=True)
    dash = Dashboard(exe, port=0)
    dash.start()
    try:
        r = requests.post(
            f"http://127.0.0.1:{dash.port}/api/credentials",
            json={"token": "NEWTOK"},
            timeout=5,
        )
        j = r.json()
        assert j["ok"] and j["saved"] == ["token"]  # partial update
        assert j["warning"] and "ip not whitelisted" in j["warning"]
        env = (tmp_path / ".env").read_text()
        assert "DHAN_CLIENT_ID=C1" in env  # untouched field preserved
        assert "DHAN_ACCESS_TOKEN=NEWTOK" in env  # replaced
        assert "DHAN_ACCESS_TOKEN=OLD" not in env
    finally:
        dash.stop()


def test_indicator_inspector(tmp_path):
    import pandas as pd
    import requests

    from dhanflip.dashboard import Dashboard

    trader = FakeTrader()
    exe, db = make_executor(tmp_path, trader, [], dry_run=True)
    exe.c["strategy"]["use_ema200_filter"] = True  # mirror real settings.yaml
    # one synthetic monitored contract + a full synthetic morning of 1m candles
    exe.s.contracts = [
        {
            "key": "NSE_FNO:777",
            "index": "NIFTY",
            "symbol": "NIFTY 15 DEC 25950 CE",
            "strike": 25950.0,
            "type": "CE",
            "expiry": "2026-12-15",
            "security_id": "777",
            "segment": "NSE_FNO",
            "lot_size": 65,
            "tick_size": 0.05,
        }
    ]
    idx = pd.date_range("2026-12-08 09:15", periods=75, freq="min", tz=IST)
    px, rows = 300.0, []
    for i, ts in enumerate(idx):
        o = px
        c = o + (1.0 if i % 3 else -0.7)
        rows.append((o, max(o, c) + 0.5, min(o, c) - 0.5, c, 1000 + i))
        px = c
    df = pd.DataFrame(
        rows, columns=["open", "high", "low", "close", "volume"], index=idx
    )
    db.upsert_candles("NSE_FNO:777", df)

    dash = Dashboard(exe, port=0)
    dash.start()
    base = f"http://127.0.0.1:{dash.port}"
    try:
        r = requests.get(f"{base}/api/contracts", timeout=5)
        assert r.status_code == 200 and r.json()["contracts"][0]["key"] == "NSE_FNO:777"

        r = requests.get(
            f"{base}/api/inspect?key=NSE_FNO:777&date=2026-12-08", timeout=10
        )
        assert r.status_code == 200, r.text
        j = r.json()
        assert j["ok"] and len(j["bars"]) == 25  # 75 minutes -> 25 three-min bars
        b0, bLast = j["bars"][0], j["bars"][-1]
        assert b0["t"] == "09:15" and bLast["t"] == "10:27"  # bar-START times
        for bar in j["bars"]:
            assert set(bar) >= {
                "t",
                "o",
                "h",
                "l",
                "c",
                "v",
                "ema50",
                "ema200",
                "vwap",
                "atr",
                "st",
                "dir",
                "flip",
                "e50",
                "vwapok",
                "e200",
                "stpx",
            }
        # Pine ta.ema seeds at the FIRST bar (no 200-bar warmup requirement),
        # so EMA200 exists early; SuperTrend needs the 10-bar ATR seed instead.
        assert bLast["ema200"] is not None and bLast["e200"] in (True, False)
        assert j["bars"][0]["st"] is None and bLast["st"] is not None
        assert j["config"]["factor"] == 4.0 and j["config"]["use_ema200_filter"] is True
        assert j["contract"]["symbol"] == "NIFTY 15 DEC 25950 CE"

        # unknown contract / empty day are clean 400s, not crashes
        r2 = requests.get(f"{base}/api/inspect?key=NOPE&date=2026-12-08", timeout=5)
        assert r2.status_code == 400 and "not monitored" in r2.json()["error"]
        r3 = requests.get(
            f"{base}/api/inspect?key=NSE_FNO:777&date=2026-01-01", timeout=5
        )
        assert r3.status_code == 400 and "no 1m candles" in r3.json()["error"]

        r4 = requests.get(f"{base}/inspect", timeout=5)
        assert r4.status_code == 200 and "Indicator inspector" in r4.text
    finally:
        dash.stop()


def test_week_signals_page(tmp_path):
    import requests

    from dhanflip.dashboard import Dashboard

    trader = FakeTrader()
    exe, db = make_executor(tmp_path, trader, [], dry_run=True)
    # seed: one signal this week (today), one from last week
    db.save_signal(
        "NSE_FNO:35028",
        {
            "id": "x1",
            "index": "NIFTY",
            "symbol": "NIFTY 26000 CE",
            "expiry": "2026-12-15",
            "security_id": "35028",
            "strike": 26000.0,
            "type": "CE",
            "direction": "LONG",
            "reference_entry": 120.0,
            "target": 140.0,
            "sl": 100.0,
            "signal_time": datetime.now(IST).isoformat(),
        },
        "HISTORICAL",
    )
    db.save_signal(
        "NSE_FNO:99999",
        {
            "id": "x2",
            "index": "SENSEX",
            "symbol": "OLD",
            "signal_time": "2026-11-30T10:00:00+05:30",
        },
        "HISTORICAL",
    )
    dash = Dashboard(exe, port=0)
    dash.start()
    try:
        r = requests.get(f"http://127.0.0.1:{dash.port}/api/week", timeout=5)
        assert r.status_code == 200
        j = r.json()
        assert j["count"] == 1  # last week's signal excluded
        assert j["signals"][0]["symbol"] == "NIFTY 26000 CE"
        r2 = requests.get(f"http://127.0.0.1:{dash.port}/week", timeout=5)
        assert r2.status_code == 200 and "Signals this week" in r2.text
    finally:
        dash.stop()


def test_dashboard_rejects_foreign_host_header(tmp_path):
    import requests

    from dhanflip.dashboard import Dashboard

    trader = FakeTrader()
    exe, db = make_executor(tmp_path, trader, [], dry_run=True)
    dash = Dashboard(exe, port=0)
    dash.start()
    try:
        r = requests.get(
            f"http://127.0.0.1:{dash.port}/api/state",
            headers={"Host": "evil.example.com"},
            timeout=5,
        )
        assert r.status_code == 403
    finally:
        dash.stop()


def test_settings_merge_overrides(tmp_path, monkeypatch):
    import dhanflip.config as cfg

    monkeypatch.setattr(cfg, "OVERRIDES_PATH", tmp_path / "ov.yaml")
    cfg.save_override("strategy", "factor", 2.5)
    cfg.save_override("", "poll_seconds", 45)
    d = cfg.settings()
    assert d["strategy"]["factor"] == 2.5
    assert d["poll_seconds"] == 45
    assert d["strategy"]["atr_period"] == 10  # untouched keys survive


def test_entry_event_names_contract_and_levels(tmp_path):
    trader = FakeTrader(available=50000.0)
    exe, db = make_executor(tmp_path, trader, [make_signal()], dry_run=True)
    exe.process(t(10, 5))
    buys = [e for e in exe.state["events"] if "BUY" in e["outcome"]]
    assert buys, "no BUY event recorded"
    msg = buys[-1]["outcome"]
    sig = make_signal()
    assert sig["symbol"] in msg  # which contract
    assert sig["type"] in msg  # CE/PE
    assert "expiry" in msg and "sec" in msg
    assert "TGT Rs" in msg and "SL Rs" in msg  # explicit levels
    assert "lot" in msg and "qty" in msg  # explicit size


def test_atm_half_up():
    assert atm_strike(26000) == 26000
    assert atm_strike(25960) == 25950
    assert atm_strike(25974) == 25950
    assert atm_strike(25975) == 26000  # exact midpoint rounds up, deterministically
    assert atm_strike(25976) == 26000


def test_stale_position_dropped_on_startup(tmp_path):
    trader = FakeTrader()
    exe, db = make_executor(tmp_path, trader, [make_signal()], dry_run=True)
    exe.state["positions"]["OLD"] = {
        "symbol": "yesterday",
        "opened_at": "2026-12-08T10:00:00+05:30",
        "qty": 65,
    }
    exe._save()
    exe._clear_stale_positions(t(10, 0))
    assert exe.state["positions"] == {}
    assert any("stale position" in e["outcome"] for e in exe.state["events"])


def test_reconcile_requires_two_confirmations(tmp_path):
    trader = FakeTrader()
    exe, db = make_executor(tmp_path, trader, [make_signal()], dry_run=False)
    exe.process(t(10, 5))
    trader.broker_positions = []  # glitchy response: position not listed
    exe._reconcile(t(10, 10))
    assert "NSE_FNO:35028" in exe.state["positions"]  # first miss: keep
    exe._reconcile(t(10, 11))
    assert "NSE_FNO:35028" not in exe.state["positions"]  # second miss: close
    assert db.count_open() == 0


def test_reconcile_resets_on_confirmed_open(tmp_path):
    trader = FakeTrader()
    exe, db = make_executor(tmp_path, trader, [make_signal()], dry_run=False)
    exe.process(t(10, 5))
    trader.broker_positions = []
    exe._reconcile(t(10, 10))  # miss 1
    trader.broker_positions = [{"securityId": "35028", "netQuantity": 780}]
    exe._reconcile(t(10, 10, 30))  # confirmed open -> counter resets
    trader.broker_positions = []
    exe._reconcile(t(10, 11))  # miss 1 again, not 2
    assert "NSE_FNO:35028" in exe.state["positions"]


def test_journal_failure_does_not_orphan_order(tmp_path, monkeypatch):
    trader = FakeTrader()
    exe, db = make_executor(tmp_path, trader, [make_signal()], dry_run=False)

    def boom(*a, **k):
        raise RuntimeError("db down")

    monkeypatch.setattr(db, "add_manual", boom)
    exe.process(t(10, 5))
    assert len(trader.orders) == 1  # order still placed at broker
    assert "NSE_FNO:35028" in exe.state["positions"]  # still tracked for EOD
    assert any("journaling failed" in e["outcome"] for e in exe.state["events"])


def test_fill_correction_on_close(tmp_path):
    trader = FakeTrader()
    exe, db = make_executor(tmp_path, trader, [make_signal()], dry_run=False)
    exe.process(t(10, 5))
    trader.broker_positions = [{"securityId": "35028", "netQuantity": 780}]
    trader.trade_rows = [
        {
            "securityId": "35028",
            "transactionType": "BUY",
            "tradedQuantity": 780,
            "tradedPrice": 120.05,
        },
        {
            "securityId": "35028",
            "transactionType": "SELL",
            "tradedQuantity": 780,
            "tradedPrice": 135.0,
        },
        {
            "securityId": "99999",
            "transactionType": "BUY",
            "tradedQuantity": 50,
            "tradedPrice": 10.0,
        },
    ]
    exe.eod_check(t(15, 21))
    trade = [x for x in db.trades() if x["signal_id"] == make_signal()["id"]][0]
    assert trade["entry"] == 120.05  # actual fill, not the estimate
    assert trade["lots"] == 12
    assert trade["exit_price"] == 135.0  # actual sell fill
    s = daily_summary(db, day=date(2026, 12, 9))
    assert s["realized_pnl_journal_inr"] == round((135.0 - 120.05) * 65 * 12, 2)


def test_holidays(tmp_path):
    from dhanflip.holidays import is_holiday

    assert is_holiday(date(2026, 12, 25))  # official: Christmas
    assert not is_holiday(date(2026, 12, 24))
    cfg = tmp_path / "config"
    cfg.mkdir()
    (cfg / "holidays.txt").write_text("2027-01-26  # user-added\n")
    assert is_holiday(date(2027, 1, 26), tmp_path)
    assert not is_holiday(date(2027, 1, 27), tmp_path)


def test_save_token_to_env(tmp_path):
    from dhanflip.config import save_token_to_env

    env = tmp_path / ".env"
    env.write_text("DHAN_CLIENT_ID=123\nDHAN_ACCESS_TOKEN=old\n# comment\n")
    save_token_to_env(env, "newtok")
    txt = env.read_text()
    assert "DHAN_ACCESS_TOKEN=newtok" in txt and "old" not in txt
    assert "DHAN_CLIENT_ID=123" in txt and "# comment" in txt
    assert oct(env.stat().st_mode)[-3:] == "600"


def test_update_fill(tmp_path):
    db = Store(tmp_path / "s.sqlite")
    tid = db.add_manual(
        "s", "c", 100.0, 1, 65, 120.0, 80.0, "2026-12-09T10:00:00+05:30"
    )
    db.update_fill(tid, entry=101.5, lots=3)
    t = db.trades()[0]
    assert t["entry"] == 101.5 and t["lots"] == 3 and t["target"] == 120.0


def test_bad_levels_skipped(tmp_path):
    trader = FakeTrader()
    # sl above premium => order would be nonsensical
    sig = make_signal(sl=150.0, target=140.0)
    exe, db = make_executor(tmp_path, trader, [sig], dry_run=False)
    exe.process(t(10, 5))
    state = db.get_state("auto_executor")
    assert trader.orders == []
    assert any("SKIP_BAD_LEVELS" in e["outcome"] for e in state["events"])


def test_dry_run_sl_exit_triggers(tmp_path):
    trader = FakeTrader()
    exe, db = make_executor(tmp_path, trader, [make_signal()], dry_run=True)
    exe.LTP_CACHE_SECONDS = 0  # each check re-reads the (fake) mark
    exe.process(t(10, 5))
    assert "NSE_FNO:35028" in exe.state["positions"]
    exe.s.broker.ltp = {"35028": 99.0}  # mark below SL 100
    exe.check_dry_exits(t(10, 6))
    assert exe.state["positions"] == {}
    assert any(
        "SL_HIT" in e["outcome"] and "simulated SELL" in e["outcome"]
        for e in exe.state["events"]
    )
    assert trader.orders == [] and trader.sells == []  # dry run never touches broker


def test_dry_run_tgt_exit_triggers(tmp_path):
    trader = FakeTrader()
    exe, db = make_executor(tmp_path, trader, [make_signal()], dry_run=True)
    exe.LTP_CACHE_SECONDS = 0
    exe.process(t(10, 5))
    exe.s.broker.ltp = {"35028": 141.0}  # mark above TGT 140
    exe.check_dry_exits(t(10, 6))
    assert exe.state["positions"] == {}
    assert any("TGT_HIT" in e["outcome"] for e in exe.state["events"])


def test_dry_run_exit_holds_mid_range_and_skips_live(tmp_path):
    trader = FakeTrader()
    exe, db = make_executor(tmp_path, trader, [make_signal()], dry_run=True)
    exe.LTP_CACHE_SECONDS = 0
    exe.process(t(10, 5))
    exe.s.broker.ltp = {"35028": 120.0}  # between SL and TGT: hold
    exe.check_dry_exits(t(10, 6))
    assert "NSE_FNO:35028" in exe.state["positions"]
    # live positions are managed by broker-side Super Orders — the monitor
    # must leave them alone even when the mark blows through a level
    exe.state["positions"]["NSE_FNO:35028"]["dry_run"] = False
    exe.s.broker.ltp = {"35028": 99.0}
    exe.check_dry_exits(t(10, 7))
    assert "NSE_FNO:35028" in exe.state["positions"]
