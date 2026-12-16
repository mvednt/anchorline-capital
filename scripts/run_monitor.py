#!/usr/bin/env python3
"""Reconcile and manage open positions.

    ./scripts/run_monitor.py                      # dry run
    ./scripts/run_monitor.py --live               # act: close what must close
    ./scripts/run_monitor.py --live --date 2026-12-18   # as if it were that day

--date is how the three-day rule gets tested without waiting three days. It
only moves the deadline comparison; everything else is live.
"""

from __future__ import annotations

import argparse
import datetime as dt
import logging
import sys

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent.parent))

from anchorline.brain.execute import Executor
from anchorline.brain.positions import PositionManager
from anchorline.config import get_settings
from anchorline.io.alpaca import AlpacaClient
from anchorline.io.db import Database


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--date", help="treat this as today, YYYY-MM-DD")
    args = ap.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)-7s %(name)s: %(message)s")

    settings = get_settings()
    if args.live and not settings.execution_enabled:
        print("Refusing to run live: EXECUTION_ENABLED is not true in .env.")
        return 2

    today = (
        dt.date.fromisoformat(args.date) if args.date
        else dt.datetime.now(dt.timezone.utc).date()
    )

    api = AlpacaClient()
    db = Database()
    manager = PositionManager(db, api)
    executor = Executor(db, api)

    with db.connect() as conn:
        # Entries first: an order sent at the open may only have filled since.
        reconciled = executor.reconcile(conn, commit=args.live)
        result = manager.run(conn, today=today, live=args.live, commit=args.live)
        result.reconciled = reconciled

    print("\n" + "=" * 78)
    print(result.summary())
    print("=" * 78)

    if result.reconciled:
        print("\nENTRIES RECONCILED")
        for symbol, change in result.reconciled:
            print(f"  {symbol:<6} {change}")

    if result.closed:
        print("\nCLOSED")
        for c in result.closed:
            print(f"  {c.symbol:<6} {c.qty} sh  ${c.entry_price:,.2f} -> ${c.exit_price:,.2f}"
                  f"  {c.pnl:+,.2f} ({c.pnl_pct:+.2%})  [{c.reason}]")
            if c.source_weight_before is not None and c.source_weight_after is not None:
                arrow = "↑" if c.source_weight_after > c.source_weight_before else "↓"
                print(f"         source trust {c.source_weight_before:.3f} {arrow} "
                      f"{c.source_weight_after:.3f}")

    if result.forced:
        print(f"\nFORCED EXIT REQUESTED: {', '.join(result.forced)}")
        print("  (market sells placed; fills land on the next cycle)")

    if result.still_open:
        print("\nSTILL HELD")
        for symbol, deadline in result.still_open:
            days = (deadline - today).days if deadline else None
            when = f"must exit by {deadline}" + (f" ({days}d)" if days is not None else "")
            print(f"  {symbol:<6} {when}")

    for e in result.errors:
        print(f"  problem: {e}")

    if not args.live and (result.forced or result.closed):
        print("\n(dry run — nothing was sent and nothing was written)")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
