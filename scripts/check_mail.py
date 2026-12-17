#!/usr/bin/env python3
"""Prove the mailbox works, in both directions, without emailing anyone.

    ./scripts/check_mail.py

Logs in over SMTP and IMAP and stops there. Worth having as its own command,
because the two ways this credential fails look nothing alike and the fix
differs: Gmail rejects an account password outright, and rejects a correct app
password that still has the spaces Google displayed it with.
"""

from __future__ import annotations

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from anchorline.config import get_settings
from anchorline.io.mailer import Mailer, MailError


def main() -> int:
    s = get_settings()

    if not s.gmail_address:
        print("GMAIL_ADDRESS is not set in .env.")
        return 2
    if not s.gmail_app_password:
        print("GMAIL_APP_PASSWORD is not set in .env.\n"
              "  Generate one at https://myaccount.google.com/apppasswords\n"
              "  (2-Step Verification must be on for that page to offer anything),\n"
              "  then: ./scripts/set_secret.py GMAIL_APP_PASSWORD")
        return 2

    pw = s.gmail_app_password
    print(f"address   {s.gmail_address}")
    print(f"password  {len(pw)} characters")
    if len(pw) != 16:
        print("          an app password is 16 characters. This looks like "
              "something else -- most likely the account password, which "
              "Gmail's SMTP has refused since 2022.")
    print(f"replies to {s.counterparty_email}\n")

    try:
        print(Mailer().check())
    except MailError as e:
        print(f"failed: {e}")
        return 1

    print("\nThe daily report can send and inbound instructions can be read.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
