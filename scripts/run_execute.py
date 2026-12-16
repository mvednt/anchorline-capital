#!/usr/bin/env python3
"""Execute today's accepted decisions as bracket orders.

    ./scripts/run_execute.py              # dry run: show what would be sent
    ./scripts/run_execute.py --live       # actually send the orders
    ./scripts/run_execute.py --live --ignore-market-hours

Dry is the default on purpose: --live places real orders on the paper account,
and the difference between the two should be a thing you typed.
"""

from __future__ import annotations

import argparse
import datetime as dt
import logging
import sys

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent.parent))

from anchorline.brain.execute import Executor
from anchorline.config import get_settings
from anchorline.io.alpaca import AlpacaClient
from anchorline.io.db import Database


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--live", action="store_true", help="send orders for real")
    ap.add_argument("--ignore-market-hours", action="store_true")
    ap.add_argument("--date", help="cycle date, YYYY-MM-DD (default: today UTC)")
    args = ap.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)-7s %(name)s: %(message)s")

    settings = get_settings()
    if args.live and not settings.execution_enabled:
        print("Refusing to run live: EXECUTION_ENABLED is not true in .env.\n"
              "That switch exists so a stray --live cannot place orders.")
        return 2

    cycle_date = (
        dt.date.fromisoformat(args.date) if args.date
        else dt.datetime.now(dt.timezone.utc).date()
    )

    api = AlpacaClient()
    db = Database()
    print(f"\nBroker    {settings.alpaca_trading_base_url}")

    executor = Executor(db, api)
    with db.connect() as conn:
        result = executor.run(
            conn, cycle_date=cycle_date, live=args.live,
            ignore_market_hours=args.ignore_market_hours,
            commit=args.live,
        )
        # An order sent is not a position held. Bring the rows into line with
        # the broker before anything reads them.
        reconciled = executor.reconcile(conn, commit=args.live)

    print("\n" + "=" * 78)
    print(result.summary())
    print("=" * 78)

    for e in result.errors:
        print(f"  problem: {e}")

    if result.submitted:
        print("\nORDERS" + ("" if args.live else " (not sent — dry run)"))
        for s in result.submitted:
            print(f"\n  {s.symbol}  buy {s.qty} @ ~${s.entry_price_ref:,.2f} "
                  f"= ${s.notional:,.0f}")
            print(f"    target  ${s.take_profit:,.2f}   stop ${s.stop_loss:,.2f}  (GTC, "
                  f"legs held at the broker)")
            print(f"    exit by {s.must_exit_by}   decision #{s.decision_id}")
            print(f"    order   {s.order_id}")

    if result.skipped:
        print(f"\nDROPPED AT THE OPEN ({len(result.skipped)})")
        for symbol, reason in result.skipped:
            print(f"  {symbol:<6} {reason}")

    if reconciled:
        print("\nRECONCILED WITH THE BROKER")
        for symbol, change in reconciled:
            print(f"  {symbol:<6} {change}")

    if not result.submitted and not result.skipped and not result.errors:
        print("\nNothing to do: no accepted decisions outstanding for this date.")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
