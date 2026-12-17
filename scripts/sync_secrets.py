#!/usr/bin/env python3
"""Push what is in .env to the repository's Actions secrets.

    ./scripts/sync_secrets.py --dry-run    # say what would be set
    ./scripts/sync_secrets.py

Eleven secrets and two variables set by hand is eleven chances to paste the
wrong thing into the wrong box, and a mistake there does not announce itself --
the job simply behaves as though the credential were absent. .env is already
the thing that works locally, so copying it up is both quicker and more likely
to be right.

Values are piped to `gh`, never passed as arguments, so they stay out of the
process list. Nothing is printed but names and lengths.

The two Vercel IDs are not secrets in the usual sense and are not in .env;
they are read from web/.vercel/project.json, which the Vercel CLI wrote when
the project was linked.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent

SECRETS = [
    "ALPACA_API_KEY_ID", "ALPACA_API_SECRET_KEY",
    "OPENROUTER_API_KEY", "GEMINI_API_KEY",
    "GMAIL_ADDRESS", "GMAIL_APP_PASSWORD",
    "DATABASE_URL", "SEC_USER_AGENT",
    "VERCEL_TOKEN",
]

# Switches and addresses, not credentials. Kept as variables so anyone
# auditing the pilot can read them without being able to read the secrets.
VARIABLES = ["EXECUTION_ENABLED", "COUNTERPARTY_EMAIL"]


def read_env() -> dict[str, str]:
    path = ROOT / ".env"
    if not path.exists():
        print(f"{path} does not exist.")
        sys.exit(1)
    out: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^([A-Z][A-Z0-9_]*)=(.*)$", line.strip())
        if m:
            out[m.group(1)] = m.group(2).strip().strip('"').strip("'")
    return out


def vercel_ids() -> dict[str, str]:
    path = ROOT / "web" / ".vercel" / "project.json"
    if not path.exists():
        return {}
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}
    ids = {}
    if d.get("orgId"):
        ids["VERCEL_ORG_ID"] = d["orgId"]
    if d.get("projectId"):
        ids["VERCEL_PROJECT_ID"] = d["projectId"]
    return ids


def put(kind: str, name: str, value: str, dry: bool) -> bool:
    if dry:
        print(f"  would set {kind:8} {name:22} ({len(value)} chars)")
        return True
    cmd = ["gh", "secret" if kind == "secret" else "variable", "set", name]
    try:
        subprocess.run(cmd, input=value, text=True, check=True,
                       cwd=ROOT, capture_output=True)
        print(f"  set {kind:8} {name:22} ({len(value)} chars)")
        return True
    except FileNotFoundError:
        print("gh is not installed. Install it, or set these in the web UI.")
        sys.exit(1)
    except subprocess.CalledProcessError as e:
        print(f"  FAILED   {name}: {(e.stderr or '').strip()[:120]}")
        return False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    env = read_env()
    env.update(vercel_ids())

    print("Reading .env" + (" (dry run)" if args.dry_run else "") + "\n")

    # The local DSN is the one most likely to be sitting in .env, and it is
    # the one value that looks fine and cannot possibly work: GitHub's runners
    # have no route to a socket under /tmp or to anybody's localhost. Syncing
    # it produces a pilot that fails every run with a connection error.
    dsn = env.get("DATABASE_URL", "")
    if dsn and any(x in dsn for x in ("localhost", "127.0.0.1", "/tmp", "?host=/", "host=/")):
        print("  DATABASE_URL in .env points at a local database:")
        print(f"    {dsn.split('@')[-1][:70]}")
        print("  GitHub's runners cannot reach that. Point .env at the hosted")
        print("  Postgres first, or set DATABASE_URL in the web UI instead.\n")
        env.pop("DATABASE_URL")

    done = skipped = failed = 0
    for name in SECRETS + ["VERCEL_ORG_ID", "VERCEL_PROJECT_ID"]:
        value = env.get(name, "")
        if not value:
            why = "local, unusable from CI" if name == "DATABASE_URL" else "empty in .env"
            print(f"  skip  secret   {name:22} ({why})")
            skipped += 1
            continue
        done += put("secret", name, value, args.dry_run)

    print()
    for name in VARIABLES:
        value = env.get(name, "")
        if not value:
            print(f"  skip  variable {name:22} (empty in .env)")
            skipped += 1
            continue
        done += put("variable", name, value, args.dry_run)

    failed = (len(SECRETS) + 2 + len(VARIABLES)) - done - skipped
    print(f"\n{done} set, {skipped} skipped, {failed} failed")
    if skipped:
        print("Anything skipped is empty in .env; fill it there, or with "
              "./scripts/set_secret.py NAME, then run this again.")
    print("\nCheck the result with: ./scripts/preflight.py --github")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
