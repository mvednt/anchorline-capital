#!/usr/bin/env python3
"""Run one decision cycle.

    ./scripts/run_decide.py            # decide, write rows, show the result
    ./scripts/run_decide.py --dry-run  # decide and show, write nothing

Writes no orders either way. Execution is a separate job that reads what this
one leaves in `decisions`.
"""

from __future__ import annotations

import argparse
import datetime as dt
import logging
import sys

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent.parent))

from anchorline.brain.decide import Decider, select_candidates, LOOKBACK_HOURS, RELEVANCE_FLOOR
from anchorline.brain.gate import PortfolioState
from anchorline.io.alpaca import AlpacaClient
from anchorline.io.db import Database


def portfolio_from_alpaca(api: AlpacaClient) -> PortfolioState:
    account = api.get_account()
    positions = {
        p["symbol"].upper(): abs(float(p.get("market_value") or 0))
        for p in api.get_positions()
    }
    return PortfolioState(
        equity=float(account.get("equity") or 0),
        cash=float(account.get("cash") or 0),
        positions=positions,
    )


def prices_for(api: AlpacaClient, symbols: list[str]) -> dict[str, float]:
    """Latest tradable price per symbol.

    Prefers the most recent trade, falls back to the midpoint of the quote. On
    the free data plan this is IEX only, so it is an indication rather than the
    NBBO -- fine for sizing, which is why the gate sizes defensively and the
    broker's bracket legs do the real protecting.
    """
    if not symbols:
        return {}
    out: dict[str, float] = {}
    snapshots = api.get_snapshots(symbols)
    for symbol, snap in (snapshots or {}).items():
        if not isinstance(snap, dict):
            continue
        price = 0.0
        trade = snap.get("latestTrade") or {}
        quote = snap.get("latestQuote") or {}
        if trade.get("p"):
            price = float(trade["p"])
        elif quote.get("ap") and quote.get("bp"):
            price = (float(quote["ap"]) + float(quote["bp"])) / 2
        elif snap.get("dailyBar", {}).get("c"):
            price = float(snap["dailyBar"]["c"])
        if price > 0:
            out[symbol.upper()] = price
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="decide but write nothing")
    ap.add_argument("--date", help="cycle date, YYYY-MM-DD (default: today UTC)")
    args = ap.parse_args()

    logging.basicConfig(
        level=logging.INFO, format="%(levelname)-7s %(name)s: %(message)s"
    )

    cycle_date = (
        dt.date.fromisoformat(args.date) if args.date else dt.datetime.now(dt.timezone.utc).date()
    )
    now = dt.datetime.now(dt.timezone.utc)

    api = AlpacaClient()
    db = Database()

    portfolio = portfolio_from_alpaca(api)
    print(f"\nAccount   equity ${portfolio.equity:,.2f}  cash ${portfolio.cash:,.2f}  "
          f"positions {portfolio.concurrent}")

    tradable = api.get_tradable_symbols()
    print(f"Tradable  {len(tradable):,} symbols")

    with db.connect() as conn:
        rows = db.recent_news(
            conn, since=now - dt.timedelta(hours=LOOKBACK_HOURS),
            min_relevance=RELEVANCE_FLOOR,
        )
        preview = select_candidates(rows, tradable=tradable, held=set(portfolio.positions))
        print(f"News      {len(rows)} items in the last {LOOKBACK_HOURS}h above "
              f"relevance {RELEVANCE_FLOOR}")
        print(f"Candidates {len(preview)}: "
              + ", ".join(f"{c.symbol}({c.score:.2f})" for c in preview))

        prices = prices_for(api, [c.symbol for c in preview])
        missing = [c.symbol for c in preview if c.symbol not in prices]
        print(f"Prices    {len(prices)} resolved"
              + (f"; no price for {', '.join(missing)}" if missing else ""))

        decider = Decider(db)

        if args.dry_run:
            result = decider.run(
                conn, cycle_date=cycle_date, portfolio=portfolio,
                prices=prices, tradable=tradable, now=now, commit=False,
            )
            conn.rollback()
            print("\n(dry run — decisions rolled back, nothing written)")
        else:
            # One decision cycle per date, enforced in the database.
            #
            # The executor's own guard is per decision row: it skips a decision
            # that already has a trade against it. That does not help here. A
            # second cycle run before the open writes a *second* accepted
            # decision for the same symbol, and both rows are unexecuted, so
            # the executor buys both. Each was sized against a portfolio that
            # did not know about the other, which is how two legal 8% positions
            # become one 16% one -- R5 breached by the system agreeing with
            # itself twice.
            #
            # Scheduling is what makes this reachable: cron can double fire,
            # and re-running the step is the first thing anyone tries after a
            # failure.
            with db.job(conn, "decide", f"decide:{cycle_date}") as claimed:
                if claimed is None:
                    print(f"\nA decision cycle for {cycle_date} has already run. "
                          f"Nothing decided; execution reads what that cycle left.")
                    return 0

                result = decider.run(
                    conn, cycle_date=cycle_date, portfolio=portfolio,
                    prices=prices, tradable=tradable, now=now, commit=True,
                )
                claimed.update(
                    candidates=result.candidates,
                    assessed=result.assessed,
                    accepted=len(result.accepted),
                    cost_usd=round(result.cost_usd, 4),
                )

    print("\n" + "=" * 78)
    print(result.summary())
    print("=" * 78)

    for w in result.warnings:
        print(f"  warning: {w}")
    for e in result.errors:
        print(f"  problem: {e}")

    if result.accepted:
        print("\nTO TRADE")
        for o in result.accepted:
            p = o.proposal
            print(f"\n  {p.symbol}  {o.qty} sh @ ${o.price:,.2f} = ${o.notional:,.0f} "
                  f"({o.pct_of_portfolio:.1%})  conviction {p.conviction:.2f}")
            print(f"    {p.rationale}")
            print(f"    subject: {p.subject_note}")
            print(f"    risk   : {p.key_risk}")
            print(f"    {p.news_url}")
    else:
        print("\nTO TRADE: nothing. A quiet day is an allowed outcome.")

    if result.rejected:
        print(f"\nPASSED OVER ({len(result.rejected)})")
        for o in sorted(result.rejected, key=lambda o: o.proposal.conviction, reverse=True):
            p = o.proposal
            print(f"  {p.symbol:<6} {p.conviction:.2f}  {o.reason}")
            if o.reason and "not about this company" in o.reason:
                print(f"         ↳ {p.subject_note}")

    print(f"\nCost      ${result.cost_usd:.4f} over {result.model_calls} calls "
          f"({result.input_tokens:,} in / {result.output_tokens:,} out) "
          f"via {', '.join(result.providers) or 'no provider'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
