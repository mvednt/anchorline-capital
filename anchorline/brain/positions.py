"""Position management: closing what is open, and learning from it.

Runs hourly through the US session. Three jobs, in order of how badly they go
wrong if skipped.

First, R4. "Every position sold within three trading days" is a promise, and
the broker's stop and target do not keep it: a position that simply drifts
sideways hits neither leg and would sit there indefinitely. Only this module
closes it on the deadline.

Second, honest records. A position closed by its stop at 02:40 IST leaves no
trace in our database until something looks. Until it does, the dashboard shows
a position the account no longer holds and the day's P&L is wrong.

Third, R11. A closed trade is evidence about the source that suggested it, and
the source weight only moves when that evidence is applied.

The order matters: reconcile what the broker already did before deciding what
to close, or a position the stop closed overnight gets a redundant market sell
and an error nobody reads.
"""

from __future__ import annotations

import datetime as dt
import logging
from dataclasses import dataclass, field

from anchorline.io.alpaca import AlpacaError

log = logging.getLogger(__name__)

# Exit reasons the schema allows; the first four are the ones we can detect.
EXIT_TAKE_PROFIT = "take_profit"
EXIT_STOP_LOSS = "stop_loss"
EXIT_MAX_DAYS = "max_holding_days"
EXIT_MANDATE = "mandate_change"
EXIT_MANUAL = "manual"


@dataclass
class Closure:
    symbol: str
    qty: int
    entry_price: float
    exit_price: float
    reason: str
    pnl: float
    pnl_pct: float
    source_weight_before: float | None = None
    source_weight_after: float | None = None

    @property
    def won(self) -> bool:
        return self.pnl > 0


@dataclass
class ManagerResult:
    today: dt.date
    live: bool
    open_before: int = 0
    closed: list[Closure] = field(default_factory=list)
    forced: list[str] = field(default_factory=list)
    still_open: list[tuple[str, dt.date]] = field(default_factory=list)
    reconciled: list[tuple[str, str]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def summary(self) -> str:
        mode = "LIVE" if self.live else "dry run"
        realised = sum(c.pnl for c in self.closed)
        return (
            f"{self.today} ({mode}): {self.open_before} open -> "
            f"{len(self.closed)} closed (${realised:+,.2f} realised), "
            f"{len(self.still_open)} still held"
        )


class PositionManager:
    def __init__(self, db, api) -> None:
        self.db = db
        self.api = api

    # -- the run -----------------------------------------------------------

    def run(
        self,
        conn,
        *,
        today: dt.date,
        live: bool = False,
        commit: bool = True,
    ) -> ManagerResult:
        result = ManagerResult(today=today, live=live)
        mandate = self.db.current_mandate(conn)
        banned = {str(s).upper() for s in (mandate.get("banned_symbols") or [])}
        paused = bool(mandate.get("trading_paused"))

        open_trades = list(conn.execute(
            "SELECT * FROM trades WHERE status IN ('open','pending') ORDER BY id"
        ))
        result.open_before = len(open_trades)
        if not open_trades:
            return result

        held = {
            p["symbol"].upper(): p for p in self.api.get_positions()
        }

        for trade in open_trades:
            symbol = trade["symbol"].upper()
            try:
                if symbol not in held:
                    # The broker closed it while we slept. Record what happened
                    # before considering any action of our own.
                    closure = self._record_broker_exit(conn, trade, live=live)
                    if closure:
                        result.closed.append(closure)
                    else:
                        result.errors.append(
                            f"{symbol}: no position and no filled exit leg found; "
                            f"left open for a human to look at"
                        )
                    continue

                reason = self._forced_exit_reason(
                    trade, today=today, banned=banned, paused=paused
                )
                if reason:
                    result.forced.append(symbol)
                    closure = self._close_now(conn, trade, reason=reason, live=live)
                    if closure:
                        result.closed.append(closure)
                    continue

                result.still_open.append((symbol, trade["must_exit_by"]))

            except AlpacaError as e:
                result.errors.append(f"{symbol}: {e}")
                log.error("position management failed for %s: %s", symbol, e)

        if commit:
            conn.commit()
        else:
            conn.rollback()
        return result

    # -- deciding to close --------------------------------------------------

    @staticmethod
    def _forced_exit_reason(
        trade, *, today: dt.date, banned: set[str], paused: bool
    ) -> str | None:
        """Why this position must be closed today, if it must.

        The deadline is inclusive: must_exit_by is the last day on which the
        position may still be held, so the sell goes in on that day rather than
        the one after it. Waiting until the day after would break R4 by exactly
        the amount that is easiest to miss.
        """
        if trade["symbol"].upper() in banned:
            return EXIT_MANDATE
        if paused:
            return EXIT_MANDATE
        if trade["must_exit_by"] and today >= trade["must_exit_by"]:
            return EXIT_MAX_DAYS
        return None

    def _close_now(self, conn, trade, *, reason: str, live: bool) -> Closure | None:
        """Sell at market, having first cleared the bracket legs out of the way.

        The open stop reserves the shares, so a close attempted while it is live
        is rejected for insufficient quantity. Cancel first, then sell.
        """
        symbol = trade["symbol"].upper()
        if not live:
            log.info("would close %s (%s)", symbol, reason)
            return None

        for order in self.api.get_orders(status="open", limit=100):
            if order["symbol"].upper() == symbol:
                try:
                    self.api.cancel_order(order["id"])
                except AlpacaError as e:
                    log.warning("could not cancel %s on %s: %s", order["id"], symbol, e)

        self.api.close_position(symbol)
        # The market sell is not instant; the fill is picked up by the next
        # cycle's reconciliation rather than guessed at here.
        conn.execute(
            "UPDATE trades SET exit_reason=%s, updated_at=now() WHERE id=%s",
            (reason, trade["id"]),
        )
        return None

    # -- recording what the broker did -------------------------------------

    def _record_broker_exit(self, conn, trade, *, live: bool) -> Closure | None:
        """Work out how a position ended, from the bracket's own legs.

        Alpaca reports the parent order with its two legs attached, so which one
        filled tells us whether the target or the stop took us out -- which is
        exactly the distinction the learning loop and the daily report need.
        """
        symbol = trade["symbol"].upper()
        exit_price = 0.0
        exit_at = None
        reason = trade.get("exit_reason")  # set if we asked for the close

        try:
            parent = self.api.get_order(trade["entry_order_id"])
        except AlpacaError:
            parent = {}

        for leg in parent.get("legs") or []:
            if (leg.get("status") or "").lower() != "filled":
                continue
            price = float(leg.get("filled_avg_price") or 0)
            if price <= 0:
                continue
            exit_price, exit_at = price, leg.get("filled_at")
            if not reason:
                reason = EXIT_TAKE_PROFIT if leg.get("type") == "limit" else EXIT_STOP_LOSS
            break

        if exit_price <= 0:
            # Closed by something outside the bracket -- our own market sell,
            # or a human in the Alpaca console. Find the most recent filled sell.
            for order in self.api.get_orders(status="closed", limit=100):
                if (order["symbol"].upper() == symbol
                        and order.get("side") == "sell"
                        and (order.get("status") or "").lower() == "filled"):
                    exit_price = float(order.get("filled_avg_price") or 0)
                    exit_at = order.get("filled_at")
                    reason = reason or EXIT_MANUAL
                    break

        if exit_price <= 0:
            return None

        entry_price = float(trade["entry_price"] or 0)
        qty = int(trade["qty"] or 0)
        if entry_price <= 0 or qty <= 0:
            return None

        pnl = round((exit_price - entry_price) * qty, 2)
        pnl_pct = round(exit_price / entry_price - 1, 6)

        if not live:
            return Closure(symbol, qty, entry_price, exit_price,
                           reason or EXIT_MANUAL, pnl, pnl_pct)

        conn.execute(
            """
            UPDATE trades
               SET status='closed', exit_price=%s, exit_at=%s, exit_reason=%s,
                   pnl=%s, pnl_pct=%s, updated_at=now()
             WHERE id=%s
            """,
            (exit_price, exit_at, reason or EXIT_MANUAL, pnl, pnl_pct, trade["id"]),
        )

        before, after = self._apply_learning(conn, trade["id"])
        return Closure(
            symbol, qty, entry_price, exit_price, reason or EXIT_MANUAL,
            pnl, pnl_pct, source_weight_before=before, source_weight_after=after,
        )

    # -- R11: the source that suggested this learns from how it went --------

    def _apply_learning(self, conn, trade_id: int) -> tuple[float | None, float | None]:
        """Feed the closed trade back into its source's weight.

        apply_trade_outcome is idempotent -- it only acts on a closed trade that
        has not been attributed -- so a repeated management cycle cannot teach
        the same lesson twice.
        """
        row = conn.execute(
            """
            SELECT s.id, s.learned_multiplier
              FROM trades t
              JOIN news_items n ON n.id = t.news_id
              JOIN sources s ON s.id = n.source_id
             WHERE t.id = %s
            """,
            (trade_id,),
        ).fetchone()
        before = float(row["learned_multiplier"]) if row else None

        result = conn.execute(
            "SELECT apply_trade_outcome(%s) AS m", (trade_id,)
        ).fetchone()
        after = float(result["m"]) if result and result["m"] is not None else None
        return before, after
