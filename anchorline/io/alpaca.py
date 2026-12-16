"""Alpaca paper-trading client.

Covers the trading API (account, positions, orders, calendar, clock) and the
market-data API (news, quotes). Authentication is the Trading API key pair sent as
``APCA-API-KEY-ID`` / ``APCA-API-SECRET-KEY`` headers -- the OAuth2 token flow is for
Broker API partners and is not needed for our own account.
"""

from __future__ import annotations

import datetime as dt
from typing import Any, Iterator, Literal

import httpx
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from anchorline.config import get_settings

Side = Literal["buy", "sell"]


class AlpacaError(RuntimeError):
    """An Alpaca API call failed."""


class AlpacaClient:
    def __init__(self, timeout: float = 30.0) -> None:
        s = get_settings()
        if not s.is_paper:
            raise AlpacaError("AlpacaClient refuses to run against a non-paper endpoint.")
        if not (s.alpaca_api_key_id and s.alpaca_api_secret_key):
            raise AlpacaError(
                "Alpaca credentials are missing. Set ALPACA_API_KEY_ID and "
                "ALPACA_API_SECRET_KEY in .env (paper account keys only)."
            )
        self._trading = s.alpaca_trading_base_url.rstrip("/")
        self._data = s.alpaca_data_base_url.rstrip("/")
        self._client = httpx.Client(
            timeout=timeout,
            headers={
                "APCA-API-KEY-ID": s.alpaca_api_key_id,
                "APCA-API-SECRET-KEY": s.alpaca_api_secret_key,
                "accept": "application/json",
            },
        )

    # -- plumbing ----------------------------------------------------------

    @retry(
        reraise=True,
        stop=stop_after_attempt(4),
        wait=wait_exponential(multiplier=1, min=1, max=20),
        retry=retry_if_exception_type((httpx.TransportError, httpx.HTTPStatusError)),
    )
    def _request(self, method: str, url: str, **kw: Any) -> Any:
        r = self._client.request(method, url, **kw)
        # 4xx other than 429 are our fault -- do not burn retries on them.
        if r.status_code == 429 or r.status_code >= 500:
            r.raise_for_status()
        if r.status_code >= 400:
            raise AlpacaError(f"{method} {url} -> {r.status_code}: {r.text[:500]}")
        return r.json() if r.content else None

    def _t(self, method: str, path: str, **kw: Any) -> Any:
        return self._request(method, f"{self._trading}{path}", **kw)

    def _d(self, method: str, path: str, **kw: Any) -> Any:
        return self._request(method, f"{self._data}{path}", **kw)

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "AlpacaClient":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # -- account -----------------------------------------------------------

    def get_account(self) -> dict:
        return self._t("GET", "/account")

    def get_positions(self) -> list[dict]:
        return self._t("GET", "/positions") or []

    def get_portfolio_history(self, period: str = "1M", timeframe: str = "1D") -> dict:
        return self._t(
            "GET",
            "/account/portfolio/history",
            params={"period": period, "timeframe": timeframe},
        )

    # -- market state ------------------------------------------------------

    def get_clock(self) -> dict:
        """Market open/closed plus the next open and close, in ET."""
        return self._t("GET", "/clock")

    def get_calendar(self, start: dt.date, end: dt.date) -> list[dict]:
        """Trading days in range -- the authority for 'three trading days' (R4)."""
        return self._t(
            "GET",
            "/calendar",
            params={"start": start.isoformat(), "end": end.isoformat()},
        )

    # -- orders ------------------------------------------------------------

    def get_orders(
        self, status: str = "all", limit: int = 500, after: dt.datetime | None = None
    ) -> list[dict]:
        params: dict[str, Any] = {"status": status, "limit": limit, "direction": "desc"}
        if after:
            params["after"] = after.isoformat()
        return self._t("GET", "/orders", params=params) or []

    def get_order(self, order_id: str) -> dict:
        """One order by id, including fill quantity and average fill price."""
        return self._t("GET", f"/orders/{order_id}")

    def submit_bracket_order(
        self,
        symbol: str,
        qty: int,
        side: Side,
        take_profit_price: float,
        stop_loss_price: float,
        client_order_id: str | None = None,
        time_in_force: str = "gtc",
    ) -> dict:
        """Place a bracket order: entry plus take-profit and stop-loss legs.

        The protective legs live on Alpaca's side, so they still work when nothing of
        ours is running -- which is the normal state of this pilot, since the US
        session runs through the Indian night.

        ``time_in_force`` defaults to GTC, and that default matters. These positions
        are held for up to three trading days (R4). Under DAY the stop and target
        expire with the session that opened them, so from the second morning the
        position would sit unprotected through exactly the hours when nobody here is
        awake to notice. GTC keeps both legs alive until the position closes.

        Bracket orders require a whole-share ``qty``; fractional and notional sizing
        are not supported for this order class.
        """
        if qty < 1:
            raise AlpacaError(f"Bracket orders need at least 1 whole share, got {qty}.")
        if take_profit_price <= stop_loss_price:
            raise AlpacaError(
                f"Bracket legs cross: take-profit {take_profit_price} is not above "
                f"stop-loss {stop_loss_price}."
            )
        payload: dict[str, Any] = {
            "symbol": symbol,
            "qty": str(int(qty)),
            "side": side,
            "type": "market",
            "time_in_force": time_in_force,
            "order_class": "bracket",
            "take_profit": {"limit_price": f"{take_profit_price:.2f}"},
            "stop_loss": {"stop_price": f"{stop_loss_price:.2f}"},
        }
        if client_order_id:
            payload["client_order_id"] = client_order_id
        return self._t("POST", "/orders", json=payload)

    def close_position(self, symbol: str) -> dict:
        """Liquidate a position at market -- used by the three-day forced exit."""
        return self._t("DELETE", f"/positions/{symbol}")

    def cancel_order(self, order_id: str) -> None:
        self._t("DELETE", f"/orders/{order_id}")

    # -- assets ------------------------------------------------------------

    def get_assets(
        self, status: str = "active", asset_class: str = "us_equity"
    ) -> list[dict]:
        """Every asset Alpaca lists. Large (thousands of rows) -- cache it."""
        return self._t(
            "GET", "/assets", params={"status": status, "asset_class": asset_class}
        ) or []

    def get_tradable_symbols(self) -> set[str]:
        """Symbols we can actually buy on this account.

        The news feed carries a great many foreign listings -- Swedish, Swiss,
        German and Canadian retail portals are well represented -- and a rationale
        written about a stock the broker will reject is worse than no rationale.
        Ingestion filters against this set before anything reaches the decision
        engine.
        """
        return {
            a["symbol"]
            for a in self.get_assets()
            if a.get("tradable") and a.get("status") == "active"
        }

    # -- market data -------------------------------------------------------

    def get_news(
        self,
        symbols: list[str] | None = None,
        start: dt.datetime | None = None,
        end: dt.datetime | None = None,
        max_items: int = 200,
        page_size: int = 50,
        include_content: bool = True,
    ) -> Iterator[dict]:
        """Stream news articles, following pagination up to ``max_items``.

        Each article carries ``headline``, ``summary``, ``source``, ``symbols`` and a
        ``url`` to the original story -- the checkable link every trade rationale needs.

        ``max_items`` is a total across pages and is the stopping condition. Alpaca's
        own ``limit`` parameter is per *page*, so an unbounded caller that drains this
        generator would otherwise walk the entire archive.

        On the free Basic plan the window ends 15 minutes before now.
        """
        if max_items < 1:
            return

        params: dict[str, Any] = {
            "limit": max(1, min(page_size, max_items, 50)),
            "sort": "desc",
            "include_content": str(include_content).lower(),
        }
        if symbols:
            params["symbols"] = ",".join(symbols)
        if start:
            params["start"] = start.isoformat()
        if end:
            params["end"] = end.isoformat()

        served = 0
        while True:
            page = self._d("GET", "/v1beta1/news", params=params)
            for article in page.get("news", []):
                yield article
                served += 1
                if served >= max_items:
                    return
            token = page.get("next_page_token")
            if not token:
                return
            params["page_token"] = token
            params["limit"] = max(1, min(page_size, max_items - served, 50))

    def get_latest_quotes(self, symbols: list[str]) -> dict:
        """Latest quote per symbol. Free tier is IEX; good enough for sizing."""
        return self._d(
            "GET",
            "/v2/stocks/quotes/latest",
            params={"symbols": ",".join(symbols), "feed": "iex"},
        ).get("quotes", {})

    def get_snapshots(self, symbols: list[str]) -> dict:
        """Daily bar, latest trade and quote per symbol -- used for sizing and gaps."""
        return self._d(
            "GET",
            "/v2/stocks/snapshots",
            params={"symbols": ",".join(symbols), "feed": "iex"},
        )
