#!/usr/bin/env python3
"""Can the pilot run unattended? One command, one answer.

    ./scripts/preflight.py
    ./scripts/preflight.py --github     # also check the Actions secrets

R1 asks for a week with no human intervention and R2 means nobody will be
awake to notice a missing credential at 11:10 UTC. Every dependency that could
be missing is therefore worth checking while someone *is* awake, deliberately,
rather than discovering it from a silent day.

Checks only. It places no orders, sends no mail, and spends nothing.
"""

from __future__ import annotations

import argparse
import pathlib
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from anchorline.config import PAPER_TRADING_HOST, get_settings

OK, FAIL, WARN = "pass", "FAIL", "warn"
ROOT = pathlib.Path(__file__).resolve().parent.parent


class Report:
    def __init__(self) -> None:
        self.rows: list[tuple[str, str, str]] = []

    def add(self, what: str, state: str, detail: str = "") -> None:
        self.rows.append((what, state, detail))

    def show(self) -> int:
        width = max(len(w) for w, _, _ in self.rows)
        print()
        for what, state, detail in self.rows:
            mark = {OK: "  ok  ", FAIL: " FAIL ", WARN: " warn "}[state]
            print(f"[{mark}] {what:<{width}}  {detail}")
        failed = [w for w, s, _ in self.rows if s == FAIL]
        warned = [w for w, s, _ in self.rows if s == WARN]
        print()
        if failed:
            print(f"{len(failed)} blocking: {', '.join(failed)}")
            print("The pilot cannot run unattended until these are fixed.")
            return 1
        if warned:
            print(f"Ready, with {len(warned)} caveat(s): {', '.join(warned)}")
            return 0
        print("Ready. Every dependency the unattended pilot needs is in place.")
        return 0


def check_broker(r: Report, s) -> None:
    if not s.is_paper:
        r.add("paper-only guard", FAIL, f"{s.alpaca_trading_base_url} is not the paper endpoint")
        return
    r.add("paper-only guard", OK, PAPER_TRADING_HOST)

    if not (s.alpaca_api_key_id and s.alpaca_api_secret_key):
        r.add("broker", FAIL, "ALPACA_API_KEY_ID / ALPACA_API_SECRET_KEY not set")
        return
    try:
        from anchorline.io.alpaca import AlpacaClient
        with AlpacaClient() as api:
            a = api.get_account()
            n = len(api.get_positions())
        r.add("broker", OK, f"account {a['account_number']}, "
                            f"${float(a['equity']):,.2f} equity, {n} open")
    except Exception as e:                                       # noqa: BLE001
        r.add("broker", FAIL, f"{type(e).__name__}: {e}")


def check_database(r: Report, s) -> None:
    if not s.database_url:
        r.add("database", FAIL, "DATABASE_URL not set")
        return
    try:
        import psycopg
        from psycopg.rows import dict_row
        with psycopg.connect(s.database_url, row_factory=dict_row, connect_timeout=15) as conn:
            host = s.database_url.split("@")[-1].split("/")[0].split("?")[0]
            on_disk = {f.name for f in (ROOT / "db" / "migrations").glob("*.sql")}
            try:
                done = {
                    row["filename"] for row in
                    conn.execute("SELECT filename FROM schema_migrations").fetchall()
                }
            except Exception:                                    # noqa: BLE001
                conn.rollback()
                r.add("database", WARN, f"{host} reachable, but no migration ledger "
                                        f"-- run ./scripts/bootstrap_db.py")
                return

            missing = on_disk - done
            if missing:
                r.add("database", FAIL, f"{host}: {len(missing)} migration(s) not applied "
                                        f"({', '.join(sorted(missing))})")
            else:
                r.add("database", OK, f"{host}, {len(done)} migrations applied")
    except Exception as e:                                       # noqa: BLE001
        r.add("database", FAIL, f"{type(e).__name__}: {str(e).splitlines()[0]}")


def check_mail(r: Report, s) -> None:
    if not s.gmail_address:
        r.add("mailbox", FAIL, "GMAIL_ADDRESS not set")
        return
    pw = s.gmail_app_password
    if not pw:
        r.add("mailbox", FAIL, "GMAIL_APP_PASSWORD not set "
                               "-- https://myaccount.google.com/apppasswords")
        return
    if len(pw) != 16:
        r.add("mailbox", FAIL, f"the password is {len(pw)} characters, not 16. "
                               f"Gmail's SMTP refuses account passwords.")
        return
    try:
        from anchorline.io.mailer import Mailer
        Mailer().check()
        r.add("mailbox", OK, f"SMTP and IMAP as {s.gmail_address}")
    except Exception as e:                                       # noqa: BLE001
        r.add("mailbox", FAIL, f"{type(e).__name__}: {e}")


def check_model(r: Report, s) -> None:
    have = [n for n, v in (("OpenRouter", s.openrouter_api_key),
                           ("Gemini", s.gemini_api_key)) if v]
    if not have:
        r.add("decision engine", FAIL, "neither OPENROUTER_API_KEY nor GEMINI_API_KEY is set")
    elif len(have) == 1:
        r.add("decision engine", WARN, f"{have[0]} only -- no fallback if it is down")
    else:
        r.add("decision engine", OK, "OpenRouter, with Gemini as fallback")


def check_runtime(r: Report, s) -> None:
    r.add("SEC EDGAR", OK if s.sec_user_agent else WARN,
          s.sec_user_agent or "SEC_USER_AGENT not set; EDGAR will refuse, other feeds still work")
    r.add("execution switch", OK if s.execution_enabled else WARN,
          "orders will be placed" if s.execution_enabled
          else "EXECUTION_ENABLED is not true -- every trading job runs dry")


def check_github(r: Report) -> None:
    # Without one of these the scheduled run cannot do its job at all.
    required = [
        "ALPACA_API_KEY_ID", "ALPACA_API_SECRET_KEY", "DATABASE_URL",
        "OPENROUTER_API_KEY", "GEMINI_API_KEY", "GMAIL_ADDRESS",
        "GMAIL_APP_PASSWORD", "SEC_USER_AGENT",
        "VERCEL_ORG_ID", "VERCEL_PROJECT_ID",
    ]
    # The deploy step in _pipeline.yml is guarded on VERCEL_TOKEN being
    # non-empty, so without it the run still ingests, decides, trades, emails
    # and commits its snapshot. Only the redeploy is skipped, which leaves the
    # published dashboard showing yesterday. That is a real problem -- the
    # dashboard is a deliverable -- but it is not the pilot being unable to
    # run, and reporting it as such would be the kind of inaccuracy that makes
    # people stop reading the check.
    optional = {
        "VERCEL_TOKEN": "the dashboard will not redeploy, so it will go stale",
    }
    needed = required + list(optional)
    try:
        out = subprocess.run(["gh", "secret", "list"], capture_output=True,
                             text=True, check=True, cwd=ROOT).stdout
    except FileNotFoundError:
        r.add("Actions secrets", WARN, "gh is not installed; cannot check")
        return
    except subprocess.CalledProcessError as e:
        r.add("Actions secrets", WARN, f"gh could not list them: {e}")
        return

    have = {line.split()[0] for line in out.splitlines() if line.strip()}
    missing_required = [n for n in required if n not in have]
    missing_optional = [n for n in optional if n not in have]
    present = len([n for n in needed if n in have])
    if not have:
        r.add("Actions secrets", FAIL, "none set -- the scheduled pilot will skip every run")
    elif missing_required:
        r.add("Actions secrets", FAIL, f"{present}/{len(needed)} set, missing: "
                                       f"{', '.join(missing_required)}")
    elif missing_optional:
        detail = "; ".join(f"no {n} -- {optional[n]}" for n in missing_optional)
        r.add("Actions secrets", WARN, f"{present}/{len(needed)} set; {detail}")
    else:
        r.add("Actions secrets", OK, f"all {len(needed)} set")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--github", action="store_true",
                    help="also check the repository's Actions secrets")
    args = ap.parse_args()

    s = get_settings()
    print("Anchorline preflight — checks only; nothing is sent, placed or spent.")

    r = Report()
    check_broker(r, s)
    check_database(r, s)
    check_mail(r, s)
    check_model(r, s)
    check_runtime(r, s)
    if args.github:
        check_github(r)
    return r.show()


if __name__ == "__main__":
    raise SystemExit(main())
