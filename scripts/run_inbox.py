#!/usr/bin/env python3
"""Read the mailbox and act on what is in it (R12, R13).

    ./scripts/run_inbox.py            # dry run: read, parse, show, change nothing
    ./scripts/run_inbox.py --live     # apply mandate changes and reply

Runs every 15 minutes through the day. A change that arrives at 19:40 is in
force for the 20:05 cycle.
"""

from __future__ import annotations

import argparse
import logging
import sys

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent.parent))

from anchorline.brain.inbox import InboxProcessor
from anchorline.brain.llm import LLMClient
from anchorline.io.db import Database
from anchorline.io.mailer import Mailer, MailError


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--limit", type=int, default=25)
    args = ap.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)-7s %(name)s: %(message)s")

    try:
        mailer = Mailer()
    except MailError as e:
        print(f"Mailbox not reachable: {e}")
        return 2

    db = Database()
    processor = InboxProcessor(db, mailer, LLMClient())

    with db.connect() as conn:
        result = processor.run(conn, live=args.live, commit=args.live,
                               limit=args.limit)

    print("\n" + "=" * 78)
    print(result.summary())
    print("=" * 78)

    for h in result.handled:
        who = h.email.from_address if h.email else "?"
        flag = "AUTHORISED" if h.authorised else "not authorised"
        print(f"\nFrom {who}  [{h.classification}, {flag}]")
        print(f"  Subject: {h.email.subject if h.email else ''}")
        if h.summary:
            print(f"  Understood: {h.summary}")
        for c in h.changes:
            print(f"  CHANGED {c.field}: {c.old} -> {c.new}"
                  + (f"   ({c.note})" if c.note else ""))
        for r in h.refusals:
            print(f"  REFUSED {r.field}: {r.reason}")
        for u in h.unsupported:
            print(f"  NO SETTING FOR: {u}")
        if h.new_version:
            print(f"  -> mandate v{h.new_version} now in force")
        if h.error:
            print(f"  problem: {h.error}")

    if not args.live and result.handled:
        print("\n(dry run — nothing applied, no replies sent, mail left unread)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
