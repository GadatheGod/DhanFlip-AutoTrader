"""Dhan TRADING endpoints: Super Orders, orders, positions, fund limits.

Deliberately separate from dhan.py, which stays strictly read-only.
Reuses the shared RateLimiter and error conventions.

NOTE: Order placement / modification / cancellation APIs require your IP to be
whitelisted on the Dhan account (Dhan docs -> Authentication -> static IP).
"""

from __future__ import annotations
import threading
import requests

from .dhan import BASE, DhanError


class DhanTrader:
    """Order-only client. No market-data endpoints live here."""

    ALLOWED_POST = {"/super/orders", "/orders"}
    ALLOWED_GET = {"/positions", "/fundlimit", "/ip/getIP", "/trades"}

    def __init__(self, client_id: str, token: str, timeout=15, limiter=None):
        if not client_id or not token:
            raise DhanError(
                "DHAN_CLIENT_ID and DHAN_ACCESS_TOKEN are required for trading"
            )
        self.client_id, self.token = client_id, token
        self.timeout = timeout
        self.limiter = limiter
        self._local = threading.local()

    def session(self):
        if not hasattr(self._local, "session"):
            s = requests.Session()
            s.headers.update(
                {
                    "access-token": self.token,
                    "client-id": self.client_id,
                    "Accept": "application/json",
                    "Content-Type": "application/json",
                }
            )
            self._local.session = s
        return self._local.session

    def _request(self, verb, path, data=None, category="data"):
        if verb == "DELETE":
            allowed = path.startswith("/super/orders/")
        elif verb == "POST":
            allowed = path in self.ALLOWED_POST
        else:
            allowed = path in self.ALLOWED_GET
        if not allowed:
            raise DhanError("Trading endpoint allowlist rejected: " + path)
        if self.limiter:
            self.limiter.acquire(category)
        try:
            res = self.session().request(
                verb, BASE + path, json=data, timeout=self.timeout
            )
        except requests.RequestException as exc:
            raise DhanError("Dhan network error: " + type(exc).__name__) from exc
        try:
            body = res.json()
        except ValueError:
            body = {"raw": res.text[:200]}
        if not res.ok or (
            isinstance(body, dict)
            and str(body.get("status", "")).lower() in ("failure", "error")
        ):
            code = body.get("errorCode", "") if isinstance(body, dict) else ""
            msg = str(body.get("errorMessage", "")) if isinstance(body, dict) else ""
            hint = ""
            if res.status_code in (401, 403):
                hint = (
                    "AUTH — access token expired/invalid or IP not whitelisted. "
                    "Regenerate at web.dhan.co (Profile -> Trading & Data APIs). "
                )
            raise DhanError(
                f"Dhan HTTP {res.status_code} {code} {hint}"
                f"{msg.replace(self.token, '[redacted]')[:200]}"
            )
        return body

    # --- trading ---------------------------------------------------------
    def super_order_buy(
        self, security_id, quantity, target_price, stop_loss_price, segment="NSE_FNO"
    ):
        """MARKET BUY with broker-side target + stop-loss legs (payload shape
        proven in RahuTrade). Returns {'orderId', 'orderStatus', 'raw'}."""
        payload = {
            "dhanClientId": self.client_id,
            "transactionType": "BUY",
            "exchangeSegment": segment,
            "productType": "INTRADAY",
            "orderType": "MARKET",
            "securityId": str(security_id),
            "quantity": int(quantity),
            "targetPrice": round(float(target_price), 2),
            "stopLossPrice": round(float(stop_loss_price), 2),
            "trailingJump": 0,
        }
        resp = self._request("POST", "/super/orders", payload)
        order_id = resp.get("orderId") or (resp.get("orderIds") or [None])[0]
        return {
            "orderId": order_id,
            "orderStatus": resp.get("orderStatus"),
            "raw": resp,
        }

    def cancel_super_order(self, order_id):
        """Cancels the ENTRY leg; Dhan cascades cancellation to all Super Order legs."""
        return self._request("DELETE", f"/super/orders/{order_id}/ENTRY_LEG")

    def market_order(
        self,
        transaction_type,
        security_id,
        quantity,
        correlation_id="dhanflip",
        segment="NSE_FNO",
    ):
        """Plain MARKET order (used for EOD square-off SELL)."""
        if transaction_type not in ("BUY", "SELL"):
            raise DhanError("transactionType must be BUY or SELL")
        payload = {
            "dhanClientId": self.client_id,
            "correlationId": str(correlation_id)[:30],
            "transactionType": transaction_type,
            "exchangeSegment": segment,
            "productType": "INTRADAY",
            "orderType": "MARKET",
            "validity": "DAY",
            "securityId": str(security_id),
            "quantity": int(quantity),
            "disclosedQuantity": 0,
            "price": 0,
            "triggerPrice": 0,
            "afterMarketOrder": False,
        }
        return self._request("POST", "/orders", payload)

    def positions(self):
        return self._request("GET", "/positions")

    def ip_check(self):
        """IP-whitelisting status for the order APIs (Dhan v2 /ip/getIP)."""
        return self._request("GET", "/ip/getIP")

    def trades(self):
        """Today's trade book: per-fill rows (transactionType, securityId,
        tradedQuantity, tradedPrice). Used to correct journal entries with
        actual fill prices."""
        body = self._request("GET", "/trades")
        return body if isinstance(body, list) else (body or {}).get("data", [])

    def fund_limit(self):
        """Available balance in ₹. Handles Dhan's historical 'availabelBalance' typo."""
        body = self._request("GET", "/fundlimit")
        data = body.get("data", body) if isinstance(body, dict) else {}
        for key in ("availableBalance", "availabelBalance"):
            v = data.get(key)
            if v is not None:
                try:
                    return float(v)
                except (TypeError, ValueError):
                    break
        raise DhanError("Fund limit response has no availableBalance")
