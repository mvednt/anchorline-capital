"""Run one ingestion cycle and report what it found.

    python scripts/run_ingest.py [--hours 24] [--max 400]
"""

from __future__ import annotations

import argparse
import datetime as dt
import logging
import sys

sys.path.insert(0, ".")

from anchorline.data.ingest import Ingestor          # noqa: E402
from anchorline.io.alpaca import AlpacaClient        # noqa: E402
from anchorline.io.db import Database                # noqa: E402
from anchorline.io.edgar import EdgarClient          # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--hours", type=int, default=24)
    ap.add_argument("--max", type=int, default=400)
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()

    logging.basicConfig(
        level=logging.WARNING if args.quiet else logging.INFO,
        format="%(levelname)s %(name)s: %(message)s",
    )

    db = Database()
    with AlpacaClient() as alpaca, EdgarClient() as edgar:
        ing = Ingestor(db, alpaca, edgar)
        started = dt.datetime.now()
        result = ing.run(lookback_hours=args.hours)
        elapsed = (dt.datetime.now() - started).total_seconds()

    print()
    print(f"ingest finished in {elapsed:.1f}s")
    for k, v in result.as_dict().items():
        print(f"  {k:<20} {v}")

    with db.connect() as conn:
        rows = conn.execute("""
            SELECT n.headline, n.event_type, n.relevance, n.url,
                   s.name AS source, s.tier, n.symbols
              FROM news_items n JOIN sources s ON s.id = n.source_id
             ORDER BY n.relevance DESC NULLS LAST LIMIT 12
        """).fetchall()

        print("\ntop-scoring items now in the database:")
        for r in rows:
            syms = ",".join(r["symbols"][:3])
            print(f"  [{r['relevance']:.3f}] {syms:<14} {r['event_type'] or '-':<22} "
                  f"({r['tier']}) {r['source'][:18]}")
            print(f"            {r['headline'][:92]}")

        mix = conn.execute("""
            SELECT feed, count(*) n, round(avg(relevance),3) avg_rel,
                   round(max(relevance),3) max_rel
              FROM news_items GROUP BY feed ORDER BY feed
        """).fetchall()
        print("\nby feed:")
        for r in mix:
            print(f"  {r['feed']:<8} n={r['n']:<5} avg={r['avg_rel']}  max={r['max_rel']}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
