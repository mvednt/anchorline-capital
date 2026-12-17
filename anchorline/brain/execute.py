"""Execution: turn accepted decisions into bracket orders at the open.

This runs about two hours after the decision cycle, at 20:05 IST, which is 09:35
in New York. Two hours is long enough for everything the decision rested on to
have moved: the price, the cash, the positions we hold, and -- if Karthik sent
an email in between -- the mandate itself. So nothing here trusts the decision
row's own arithmetic. Every accepted decision is put through the same gate a
second time, against live broker state and the mandate as it stands now, and
only what survives that is sent.

Re-running the gate is not belt and braces. R12 says a mandate change is
followed from the moment it arrives; a decision taken under the old rules and
executed under the new ones would break that quietly, which is the worst way to
break it.

Nothing here decides anything. If a symbol is not in today's accepted decisions,
it cannot be bought, however attractive it looks at the open.
"""

from __future__ import annotations

import datetime as dt
import logging
from dataclasses import dataclass, field
from typing import Any

from anchorline.brain import gate as gate_mod
from anchorline.brain.gate import GateOutcome, PortfolioState, Proposal
from anchorline.data import classify
from anchorline.io.alpaca import AlpacaError

log = logging.getLogger(__name__)


class ExecutionError(RuntimeError):
    pass


@dataclass
class Submission:
    symbol: str
    qty: int
    decision_id: int
    order_id: str
    entry_price_ref: float
    take_profit: float
    stop_loss: float
    must_exit_by: dt.date
    notional: float


@dataclass
class ExecutionResult:
    cycle_date: dt.date
    live: bool
    considered: int = 0
    submitted: list[Submission] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def summary(self) -> str:
        mode = "LIVE" if self.live else "dry run"
        return (
            f"{self.cycle_date} ({mode}): {self.considered} accepted decisions -> "
            f"{len(self.submitted)} orders sent, {len(self.skipped)} dropped"
        )


def exit_deadline(
    trading_days: list[dt.date], entry_day: dt.date, max_holding_days: int
) -> dt.date:
    """The last trading day on which a position opened today may still be held.

    R4 is "sold within three trading days", and trading days are not calendar
    days: a Thursday entry runs out on Monday, and a holiday pushes it further.
    Alpaca's own calendar is the authority, so weekends and market holidays are
    handled by asking rather than by arithmetic.
    """
    forward = sorted(d for d in trading_days if d >= entry_day)
    if not forward:
        raise ExecutionError(
            f"No trading days on or after {entry_day} in the calendar supplied."
        )
    index = max(1, int(max_holding_days)) - 1
    return forward[min(index, len(forward) - 1)]


def bracket_prices(
    reference_price: float, *, take_profit_pct: float, stop_loss_pct: float
) -> tuple[float, float]:
    """Target and stop, as absolute prices, from the mandate's percentages.

    Computed off the last trade rather than the fill, because Alpaca wants both
    legs at submission and the fill price does not exist yet. A market order at
    the open can fill away from this reference, so the realised stop distance is
    approximate -- which is a reason to keep the stop wide enough to survive the
    opening spread, not a reason to skip it.
    """
    take_profit = round(reference_price * (1 + take_profit_pct), 2)
    stop_loss = round(reference_price * (1 - stop_loss_pct), 2)
    if take_profit <= stop_loss:
        raise ExecutionError(
            f"Bracket legs cross at reference {reference_price}: "
            f"tp {take_profit} <= sl {stop_loss}"
        )
    return take_profit, stop_loss


class Executor:
    def __init__(self, db, api) -> None:
        self.db = db
        self.api = api

    # -- reading what the decision cycle left ------------------------------

    def pending_decisions(self, conn, cycle_date: dt.date) -> list[dict]:
        """Today's accepted decisions that have not already been acted on.

        The left join against trades is the idempotency guard that matters: a
        cron that double-fires must not buy the same thing twice.
        """
        return list(
            conn.execute(
                """
                SELECT d.id, d.cycle_date, d.symbol, d.conviction, d.rationale,
                       d.news_id, d.mandate_version, n.url AS news_url, n.headline
                  FROM decisions d
                  JOIN news_items n ON n.id = d.news_id
                  LEFT JOIN trades t ON t.decision_id = d.id
                 WHERE d.cycle_date = %s
                   AND d.accepted
                   AND t.id IS NULL
                 ORDER BY d.conviction DESC
                """,
                (cycle_date,),
            )
        )

    # -- the run -----------------------------------------------------------

    def run(
        self,
        conn,
        *,
        cycle_date: dt.date,
        live: bool = False,
        ignore_market_hours: bool = False,
        commit: bool = True,
    ) -> ExecutionResult:
        result = ExecutionResult(cycle_date=cycle_date, live=live)

        clock = self.api.get_clock()
        if not clock.get("is_open") and not ignore_market_hours:
            result.errors.append(
                f"market is closed (next open {clock.get('next_open')}); nothing sent"
            )
            return result

        mandate = self.db.current_mandate(conn)
        if mandate.get("trading_paused"):
            result.errors.append("mandate has trading paused; nothing sent")
            return result

        decisions = self.pending_decisions(conn, cycle_date)
        result.considered = len(decisions)
        if not decisions:
            return result

        account = self.api.get_account()
        positions = {
            p["symbol"].upper(): abs(float(p.get("market_value") or 0))
            for p in self.api.get_positions()
        }
        portfolio = PortfolioState(
            equity=float(account.get("equity") or 0),
            cash=float(account.get("cash") or 0),
            positions=positions,
            new_positions_today=self._opened_today(conn, cycle_date),
        )

        symbols = [d["symbol"].upper() for d in decisions]
        prices = self._prices(symbols)

        # Re-run the gate against live state, strongest conviction first. The
        # batch form carries cash and slots forward between orders, so four
        # decisions that each fitted at 18:00 cannot together overcommit now.
        #
        # Sectors are resolved here too, and not inherited from the decision
        # cycle. The gap between deciding and executing is where the mandate
        # can change: an email banning a sector at 19:40 has to stop the order
        # that was queued at 16:40, and only a check at this end can do that.
        # The lookups are almost all cache hits by now, since the decision
        # cycle asked about these same symbols hours earlier.
        proposals = [self._proposal(d) for d in decisions]
        resolution = classify.resolve(
            conn,
            {p.symbol.upper() for p in proposals} | set(positions),
        )
        outcomes, _ = gate_mod.evaluate_batch(
            proposals,
            mandate=mandate,
            portfolio=portfolio,
            prices=prices,
            sectors=resolution.sectors,
        )
        by_symbol = {d["symbol"].upper(): d for d in decisions}

        trading_days = self._trading_days(cycle_date)
        tp_pct = float(mandate.get("take_profit_pct", 0.06))
        sl_pct = float(mandate.get("stop_loss_pct", 0.04))
        max_days = int(mandate.get("max_holding_days", 3))

        for outcome in outcomes:
            symbol = outcome.proposal.symbol.upper()
            decision = by_symbol[symbol]

            if not outcome.accepted:
                # It passed at 18:00 and fails now. That is the re-check doing
                # its job, and it is recorded rather than silently dropped.
                reason = f"re-check at open: {outcome.reason}"
                result.skipped.append((symbol, reason))
                self._record_skip(conn, decision, reason, cycle_date)
                continue

            try:
                self._submit(
                    conn, result, decision=decision, outcome=outcome,
                    trading_days=trading_days, cycle_date=cycle_date,
                    tp_pct=tp_pct, sl_pct=sl_pct, max_days=max_days, live=live,
                )
            except (AlpacaError, ExecutionError) as e:
                msg = f"{symbol}: {e}"
                result.errors.append(msg)
                log.error("execution failed for %s: %s", symbol, e)

        if commit:
            conn.commit()
        else:
            conn.rollback()
        return result

    # -- reconciliation ----------------------------------------------------

    def reconcile(self, conn, *, commit: bool = True) -> list[tuple[str, str]]:
        """Bring our record of pending entries into line with the broker's.

        A row is written the moment an order is sent, before anyone knows
        whether it filled. Until this runs, the trade says `pending` while the
        position is actually open -- and the dashboard would be reporting a
        position that the book does not show. Run after execution, and again on
        the monitor cycle, since an order sent at the open can fill later.
        """
        changes: list[tuple[str, str]] = []
        rows = list(conn.execute(
            "SELECT id, symbol, entry_order_id FROM trades WHERE status = 'pending'"
        ))

        for row in rows:
            try:
                order = self.api.get_order(row["entry_order_id"])
            except AlpacaError as e:
                changes.append((row["symbol"], f"could not read order: {e}"))
                continue

            status = (order.get("status") or "").lower()
            filled_qty = int(float(order.get("filled_qty") or 0))
            avg = float(order.get("filled_avg_price") or 0)

            if status == "filled" and filled_qty > 0 and avg > 0:
                conn.execute(
                    """
                    UPDATE trades
                       SET status='open', qty=%s, entry_price=%s, entry_at=%s,
                           entry_value=%s, updated_at=now()
                     WHERE id=%s
                    """,
                    (filled_qty, avg, order.get("filled_at"),
                     round(filled_qty * avg, 2), row["id"]),
                )
                changes.append((row["symbol"], f"open: {filled_qty} @ ${avg:,.2f}"))

            elif status in ("canceled", "cancelled", "expired", "rejected", "suspended"):
                # No position was opened, so this is not a trade. Marked rather
                # than deleted: a trade the broker refused is worth being able
                # to look up later.
                conn.execute(
                    "UPDATE trades SET status=%s, updated_at=now() WHERE id=%s",
                    ("rejected" if status == "rejected" else "cancelled", row["id"]),
                )
                changes.append((row["symbol"], f"not opened: {status}"))

            elif status == "partially_filled" and filled_qty > 0 and avg > 0:
                # Treated as open at the quantity actually held. The bracket
                # legs Alpaca created cover the filled quantity, so what we hold
                # is protected; recording the ordered quantity would overstate
                # the position on every report that follows.
                conn.execute(
                    """
                    UPDATE trades
                       SET status='open', qty=%s, entry_price=%s, entry_value=%s,
                           updated_at=now()
                     WHERE id=%s
                    """,
                    (filled_qty, avg, round(filled_qty * avg, 2), row["id"]),
                )
                changes.append((row["symbol"], f"partial: {filled_qty} @ ${avg:,.2f}"))

        if commit:
            conn.commit()
        return changes

    # -- one order ---------------------------------------------------------

    def _submit(
        self, conn, result: ExecutionResult, *, decision: dict, outcome: GateOutcome,
        trading_days: list[dt.date], cycle_date: dt.date,
        tp_pct: float, sl_pct: float, max_days: int, live: bool,
    ) -> None:
        symbol = outcome.proposal.symbol.upper()
        take_profit, stop_loss = bracket_prices(
            outcome.price, take_profit_pct=tp_pct, stop_loss_pct=sl_pct
        )
        must_exit_by = exit_deadline(trading_days, cycle_date, max_days)

        # Derived from the decision, so a retry of the same decision collides
        # at the broker instead of opening a second position.
        client_order_id = f"anchorline-d{decision['id']}"

        if not live:
            result.submitted.append(Submission(
                symbol=symbol, qty=outcome.qty, decision_id=decision["id"],
                order_id=f"(dry){client_order_id}", entry_price_ref=outcome.price,
                take_profit=take_profit, stop_loss=stop_loss,
                must_exit_by=must_exit_by, notional=outcome.notional,
            ))
            return

        order = self.api.submit_bracket_order(
            symbol=symbol, qty=outcome.qty, side="buy",
            take_profit_price=take_profit, stop_loss_price=stop_loss,
            client_order_id=client_order_id,
        )

        conn.execute(
            """
            INSERT INTO trades
                (symbol, side, qty, news_id, decision_id, rationale, mandate_version,
                 entry_order_id, pct_of_portfolio, take_profit_price, stop_loss_price,
                 must_exit_by, status, entry_value)
            VALUES (%s,'buy',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'pending',%s)
            """,
            (
                symbol, outcome.qty, decision["news_id"], decision["id"],
                decision["rationale"], decision["mandate_version"],
                order["id"], outcome.pct_of_portfolio, take_profit, stop_loss,
                must_exit_by, outcome.notional,
            ),
        )

        result.submitted.append(Submission(
            symbol=symbol, qty=outcome.qty, decision_id=decision["id"],
            order_id=order["id"], entry_price_ref=outcome.price,
            take_profit=take_profit, stop_loss=stop_loss,
            must_exit_by=must_exit_by, notional=outcome.notional,
        ))

    # -- helpers -----------------------------------------------------------

    def _proposal(self, decision: dict) -> Proposal:
        """Rebuild the proposal from its stored decision.

        subject_confirmed and direction are not re-derived: the row exists and
        is accepted, which is the record that the model confirmed both. What the
        re-check is for is the state that has moved since -- price, cash, slots
        and the mandate.
        """
        return Proposal(
            symbol=decision["symbol"].upper(),
            news_id=int(decision["news_id"]),
            news_url=decision.get("news_url") or "",
            headline=decision.get("headline") or "",
            direction="bullish",
            subject_confirmed=True,
            subject_note="",
            conviction=float(decision["conviction"]),
            rationale=decision.get("rationale") or "",
        )

    def _prices(self, symbols: list[str]) -> dict[str, float]:
        if not symbols:
            return {}
        out: dict[str, float] = {}
        for symbol, snap in (self.api.get_snapshots(symbols) or {}).items():
            if not isinstance(snap, dict):
                continue
            trade = snap.get("latestTrade") or {}
            quote = snap.get("latestQuote") or {}
            price = 0.0
            if trade.get("p"):
                price = float(trade["p"])
            elif quote.get("ap") and quote.get("bp"):
                price = (float(quote["ap"]) + float(quote["bp"])) / 2
            if price > 0:
                out[symbol.upper()] = price
        return out

    def _trading_days(self, cycle_date: dt.date) -> list[dt.date]:
        rows = self.api.get_calendar(cycle_date, cycle_date + dt.timedelta(days=30))
        return [dt.date.fromisoformat(r["date"]) for r in rows]

    def _opened_today(self, conn, cycle_date: dt.date) -> int:
        row = conn.execute(
            "SELECT count(*) AS n FROM trades WHERE created_at::date = %s",
            (cycle_date,),
        ).fetchone()
        return int(row["n"]) if row else 0

    def _record_skip(self, conn, decision: dict, reason: str, cycle_date: dt.date) -> None:
        """Leave a trace that an accepted decision was not acted on.

        Written as a fresh rejected decision rather than by editing the original:
        the 18:00 decision was correct when it was taken, and overwriting it
        would lose the fact that conditions changed.
        """
        conn.execute(
            """
            INSERT INTO decisions
                (cycle_date, symbol, action, conviction, rationale, news_id,
                 mandate_version, accepted, rejection_reason, llm_model)
            VALUES (%s,%s,'hold',%s,%s,%s,%s,false,%s,'rule-gate')
            """,
            (
                cycle_date,
                decision["symbol"], decision["conviction"],
                f"Not executed. {reason}\nOriginal reasoning:\n{decision['rationale']}",
                decision["news_id"], decision["mandate_version"], reason,
            ),
        )
