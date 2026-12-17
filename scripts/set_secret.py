#!/usr/bin/env python3
"""Put a credential into .env without it appearing anywhere it should not.

    ./scripts/set_secret.py GMAIL_APP_PASSWORD
    ./scripts/set_secret.py GMAIL_APP_PASSWORD --github
    pbpaste | ./scripts/set_secret.py DATABASE_URL --stdin

Typed at a prompt that does not echo, so it stays out of the terminal, out of
shell history, and out of any transcript. --github also sets it as a repository
secret via the gh CLI, piped rather than passed as an argument so it never
appears in the process list.

Whitespace is stripped, which matters more than it sounds: Google shows an app
password as four groups of four -- "abcd efgh ijkl mnop" -- and pasting it the
way it is displayed is the single most common reason Gmail SMTP rejects a
credential that is in fact correct.
"""

from __future__ import annotations

import argparse
import getpass
import pathlib
import re
import subprocess
import sys

ENV = pathlib.Path(__file__).resolve().parent.parent / ".env"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("name", help="e.g. GMAIL_APP_PASSWORD")
    ap.add_argument("--github", action="store_true",
                    help="also set it as a GitHub Actions secret")
    ap.add_argument("--stdin", action="store_true",
                    help="read the value from stdin, e.g. pbpaste | %(prog)s NAME --stdin")
    args = ap.parse_args()
    name = args.name.upper()

    if args.stdin:
        # getpass() reads from the terminal, and some terminals will not paste
        # into it -- Cmd+V silently does nothing, which is indistinguishable
        # from a successful paste because nothing echoes either way. Piping
        # avoids the whole problem and still keeps the value off the command
        # line, out of shell history and out of the process list.
        value = sys.stdin.read()
    else:
        value = getpass.getpass(f"{name} (not echoed): ")
    value = "".join(value.split())
    if not value:
        print("nothing entered; .env unchanged")
        return 1

    if not ENV.exists():
        print(f"{ENV} does not exist. Copy .env.example to .env first.")
        return 1

    text = ENV.read_text(encoding="utf-8")
    line = f"{name}={value}"
    if re.search(rf"^{re.escape(name)}=", text, re.M):
        text = re.sub(rf"^{re.escape(name)}=.*$", line, text, flags=re.M)
        what = "updated"
    else:
        text = text.rstrip("\n") + f"\n{line}\n"
        what = "added"
    ENV.write_text(text, encoding="utf-8")
    ENV.chmod(0o600)
    print(f"{what} {name} in .env ({len(value)} characters)")

    if args.github:
        try:
            subprocess.run(["gh", "secret", "set", name], input=value,
                           text=True, check=True)
            print(f"set {name} as a GitHub Actions secret")
        except FileNotFoundError:
            print("gh is not installed, so the GitHub secret was not set.")
            return 1
        except subprocess.CalledProcessError as e:
            print(f"gh could not set the secret: {e}")
            return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
