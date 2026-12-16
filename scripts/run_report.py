#!/usr/bin/env python3
"""Compose the daily report, and optionally send it.

    ./scripts/run_report.py                 # print it
    ./scripts/run_report.py --html out.html # also write the HTML to look at
    ./scripts/run_report.py --send          # send it to the counterparty

Sending needs GMAIL_APP_PASSWORD. Composing does not, so the report can be
checked before any mail credential exists.
"""

from __future__ import annotations

import argparse
import datetime as dt
import logging
import sys

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent.parent))

from anchorline.brain import report as report_mod
from anchorline.config import get_settings
from anchorline.io.alpaca import AlpacaClient
from anchorline.io.db import Database


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--send", action="store_true", help="email it to the counterparty")
    ap.add_argument("--to", help="override the recipient")
    ap.add_argument("--html", help="write the HTML version to this path")
    ap.add_argument("--date", help="report date, YYYY-MM-DD")
    args = ap.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)-7s %(name)s: %(message)s")
    settings = get_settings()

    report_date = (
        dt.date.fromisoformat(args.date) if args.date
        else dt.datetime.now(dt.timezone.utc).date()
    )

    account = AlpacaClient().get_account()
    with Database().connect() as conn:
        data = report_mod.gather(
            conn,
            report_date=report_date,
            equity=float(account.get("equity") or 0),
            cash=float(account.get("cash") or 0),
        )

        text = report_mod.render_text(data)
        html = report_mod.render_html(data)
        subject = report_mod.subject_line(data)

        print("\nSubject: " + subject)
        print("=" * 72)
        print(text)

        if args.html:
            with open(args.html, "w", encoding="utf-8") as fh:
                fh.write(html)
            print(f"\n[html written to {args.html}]")

        if not args.send:
            print("\n(not sent — pass --send to email it)")
            return 0

        from anchorline.io.mailer import Mailer, MailError

        recipient = args.to or settings.counterparty_email

        # Claim the day's slot before sending, not after. The partial unique
        # index on (report_date) where kind='daily_report' is what stops a
        # double-firing cron sending two reports -- but only if the row goes in
        # first. Recording afterwards leaves a window where the mail is out and
        # nothing says so, and the next run sends it again.
        claim = conn.execute(
            """
            INSERT INTO emails_out (kind, to_addr, subject, body, report_date)
            VALUES ('daily_report', %s, %s, %s, %s)
            ON CONFLICT DO NOTHING
            RETURNING id
            """,
            (recipient, subject, text, report_date),
        ).fetchone()

        if claim is None:
            conn.rollback()
            print(f"\nAlready sent a report for {report_date}; not sending another.")
            return 0

        try:
            message_id = Mailer().send(
                to=recipient, subject=subject, text=text, html=html
            )
        except MailError as e:
            # Give the slot back, so a fixed credential can still send today.
            conn.rollback()
            print(f"\nCould not send: {e}")
            return 1

        conn.execute(
            "UPDATE emails_out SET gmail_message_id=%s WHERE id=%s",
            (message_id, claim["id"]),
        )
        conn.commit()
        print(f"\nSent to {recipient}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
