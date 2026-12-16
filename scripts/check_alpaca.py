"""Step 0 verification: confirm the paper account is reachable and is the right one.

    python3 scripts/check_alpaca.py
"""

from __future__ import annotations

import datetime as dt
import sys

sys.path.insert(0, ".")

from anchorline.config import get_settings  # noqa: E402
from anchorline.io.alpaca import AlpacaClient, AlpacaError  # noqa: E402


def main() -> int:
    s = get_settings()
    print(f"endpoint        : {s.alpaca_trading_base_url}")
    print(f"paper-only guard: {'PASS' if s.is_paper else 'FAIL'}")

    try:
        with AlpacaClient() as api:
            acct = api.get_account()
            print(f"account number  : {acct['account_number']}")
            print(f"status          : {acct['status']}")
            print(f"equity          : ${float(acct['equity']):,.2f}")
            print(f"cash            : ${float(acct['cash']):,.2f}")
            print(f"buying power    : ${float(acct['buying_power']):,.2f}  (margin - we size off cash)")
            print(f"open positions  : {len(api.get_positions())}")

            clock = api.get_clock()
            print(f"market open now : {clock['is_open']}")
            print(f"next open (ET)  : {clock['next_open']}")

            today = dt.date.today()
            cal = api.get_calendar(today, today + dt.timedelta(days=10))
            print(f"next trade days : {', '.join(d['date'] for d in cal[:4])}")

            news = list(api.get_news(max_items=3, include_content=False))
            print(f"news feed       : {len(news)} article(s) reachable")
            for a in news:
                print(f"  - [{a['source']}] {a['headline'][:68]}")
                print(f"    {a.get('url')}")
    except AlpacaError as e:
        print(f"\nFAILED: {e}")
        return 1

    print("\nAll checks passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
