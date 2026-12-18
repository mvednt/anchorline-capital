#!/usr/bin/env python3
"""Write the dashboard's data as a JSON file the site is built from.

    ./scripts/export_snapshot.py

The dashboard does not talk to the database. R16 is blunt -- a link that does
not open scores zero -- and a dashboard that queries a database at request time
has a dependency that can be asleep, rate limited, or rotated out of
credentials on the morning somebody opens the link. A free-tier Postgres pauses
after a week of inactivity, which is roughly the length of this pilot.

So the pipeline writes this file, the site is built from it, and the pages are
static. The cost is that the dashboard is as fresh as the last pipeline run,
which for a system whose whole cycle is daily is no cost at all.
"""

from __future__ import annotations

import datetime as dt
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from anchorline.config import get_settings
from anchorline.data.sectors import exposure_by_sector
from anchorline.io.alpaca import AlpacaClient
from anchorline.io.db import Database

OUT = pathlib.Path(__file__).resolve().parent.parent / "web" / "data" / "snapshot.json"
STARTING_EQUITY = 100_000.0


def f(v, default=0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def iso(v):
    return v.isoformat() if hasattr(v, "isoformat") else (str(v) if v else None)


def main() -> int:
    account = {}
    try:
        account = AlpacaClient().get_account()
    except Exception as e:                                   # noqa: BLE001
        print(f"warning: could not reach Alpaca ({e}); using database figures")

    equity = f(account.get("equity"), STARTING_EQUITY)
    cash = f(account.get("cash"), STARTING_EQUITY)

    with Database().connect() as conn:
        mandate_row = conn.execute(
            "SELECT version, policy, origin, rationale, effective_from "
            "FROM mandate_versions ORDER BY version DESC LIMIT 1"
        ).fetchone()
        policy = dict(mandate_row["policy"]) if mandate_row else {}

        history = [{
            "version": r["version"],
            "origin": r["origin"],
            "changed": r["changed_fields"],
            "rationale": r["rationale"],
            "at": iso(r["effective_from"]),
        } for r in conn.execute(
            "SELECT version, origin, changed_fields, rationale, effective_from "
            "FROM mandate_versions ORDER BY version"
        )]

        # One read, used by positions, closed trades and decisions alike. The
        # sector is stored per symbol rather than recomputed here so that the
        # dashboard shows the classification a trade was actually judged
        # against, not whatever the mapping table says this week.
        sector_of = {
            r["symbol"]: r["sector"]
            for r in conn.execute("SELECT symbol, sector FROM symbol_sectors")
        }

        positions = [{
            "symbol": r["symbol"],
            "sector": sector_of.get(r["symbol"], "unclassified"),
            "qty": int(r["qty"] or 0),
            "entryPrice": f(r["entry_price"]),
            "entryValue": f(r["entry_value"]),
            "mustExitBy": iso(r["must_exit_by"]),
            "takeProfit": f(r["take_profit_price"]),
            "stopLoss": f(r["stop_loss_price"]),
            "conviction": f(r["conviction"]),
            "pctOfPortfolio": f(r["pct_of_portfolio"]),
            "rationale": r["rationale"],
            "headline": r["headline"],
            "url": r["url"],
            "source": r["source_name"],
        } for r in conn.execute("""
            SELECT t.symbol, t.qty, t.entry_price, t.entry_value, t.must_exit_by,
                   t.take_profit_price, t.stop_loss_price, t.pct_of_portfolio,
                   t.rationale, d.conviction,
                   n.headline, n.url, s.name AS source_name
              FROM trades t
              JOIN news_items n ON n.id = t.news_id
              JOIN sources s ON s.id = n.source_id
              LEFT JOIN decisions d ON d.id = t.decision_id
             WHERE t.status = 'open'
             ORDER BY t.must_exit_by, t.symbol
        """)]

        closed = [{
            "symbol": r["symbol"],
            "sector": sector_of.get(r["symbol"], "unclassified"),
            "qty": int(r["qty"] or 0),
            "entryPrice": f(r["entry_price"]),
            "exitPrice": f(r["exit_price"]),
            "pnl": f(r["pnl"]),
            "pnlPct": f(r["pnl_pct"]),
            "reason": r["exit_reason"],
            "entryAt": iso(r["entry_at"]),
            "exitAt": iso(r["exit_at"]),
            "headline": r["headline"],
            "url": r["url"],
            "source": r["source_name"],
        } for r in conn.execute("""
            SELECT t.symbol, t.qty, t.entry_price, t.exit_price, t.pnl, t.pnl_pct,
                   t.exit_reason, t.entry_at, t.exit_at,
                   n.headline, n.url, s.name AS source_name
              FROM trades t
              JOIN news_items n ON n.id = t.news_id
              JOIN sources s ON s.id = n.source_id
             WHERE t.status = 'closed'
             ORDER BY t.exit_at DESC NULLS LAST
        """)]

        decisions = [{
            "date": iso(r["cycle_date"]),
            "symbol": r["symbol"],
            "sector": sector_of.get(r["symbol"], "unclassified"),
            "accepted": bool(r["accepted"]),
            "conviction": f(r["conviction"]),
            "rejection": r["rejection_reason"],
            "rationale": r["rationale"],
            "headline": r["headline"],
            "url": r["url"],
            "source": r["source_name"],
        } for r in conn.execute("""
            SELECT d.cycle_date, d.symbol, d.accepted, d.conviction,
                   d.rejection_reason, d.rationale,
                   n.headline, n.url, s.name AS source_name
              FROM decisions d
              JOIN news_items n ON n.id = d.news_id
              JOIN sources s ON s.id = n.source_id
             ORDER BY d.cycle_date DESC, d.accepted DESC, d.conviction DESC
             LIMIT 200
        """)]

        sources = [{
            "name": r["name"],
            "tier": r["tier"],
            "baseWeight": f(r["base_weight"]),
            "learned": f(r["learned_multiplier"]),
            "effective": f(r["effective_weight"]),
            "attributed": int(r["trades_attributed"] or 0),
            "won": int(r["trades_won"] or 0),
        } for r in conn.execute("""
            SELECT name, tier, base_weight, learned_multiplier, effective_weight,
                   trades_attributed, trades_won
              FROM source_effective_weight
             ORDER BY trades_attributed DESC, effective_weight DESC
        """)]

        cost_by_day = [{
            "day": iso(r["day"]), "amount": f(r["amount"]),
            "inputTokens": int(r["it"] or 0), "outputTokens": int(r["ot"] or 0),
        } for r in conn.execute("""
            SELECT day, sum(amount_usd) AS amount,
                   sum(input_tokens) AS it, sum(output_tokens) AS ot
              FROM costs GROUP BY day ORDER BY day
        """)]

        news_count = conn.execute(
            "SELECT count(*) AS n FROM news_items").fetchone()["n"]
        emails_in = conn.execute(
            "SELECT count(*) AS n FROM emails_in").fetchone()["n"]
        reports_sent = conn.execute(
            "SELECT count(*) AS n FROM emails_out WHERE kind='daily_report'"
        ).fetchone()["n"]

        families = [{
            "name": r["name"],
            "contact": r["contact_name"],
            "sharePct": f(r["share_pct"]),
            "slug": r["access_slug"],
        } for r in conn.execute(
            "SELECT name, contact_name, share_pct, access_slug "
            "FROM families ORDER BY share_pct DESC, name"
        )]

    realised = sum(c["pnl"] for c in closed)
    cost_total = sum(c["amount"] for c in cost_by_day)
    today = dt.datetime.now(dt.timezone.utc).date()
    cost_today = sum(c["amount"] for c in cost_by_day if c["day"] == today.isoformat())
    cycle_dates = sorted({d["date"] for d in decisions if d["date"]})
    quiet = [d for d in cycle_dates
             if not any(x["accepted"] for x in decisions if x["date"] == d)]

    # R5 and R4 are promises, so the dashboard states whether they currently
    # hold rather than asserting that they do.
    largest = max((p["entryValue"] for p in positions), default=0.0)
    overdue = [p["symbol"] for p in positions
               if p["mustExitBy"] and p["mustExitBy"] < today.isoformat()]

    # What the book is actually exposed to, by sector. Built from open
    # positions only: a closed trade is no longer a risk, and a decision that
    # was passed over never was one.
    #
    # Deliberately the same function the gate sizes against, rather than the
    # three lines it would take to total these up here. If the dashboard and
    # the gate ever computed exposure differently, the page would report a cap
    # as holding while the thing enforcing it disagreed -- and the page is what
    # anyone would check first.
    exposure = exposure_by_sector(
        {p["symbol"]: p["entryValue"] for p in positions},
        {p["symbol"]: p["sector"] for p in positions},
    )
    sector_exposure = sorted(
        ({"sector": k, "value": v, "pct": (v / equity) if equity else 0.0}
         for k, v in exposure.items()),
        key=lambda x: -x["value"],
    )

    # The sector mix of the most recent cycle's candidates -- not exposure, and
    # labelled as such on the page. It answers a different question, and on a
    # pilot that is flat most days it is the one with an answer: not "what are
    # we holding" but "what is the system finding". A cycle where most of what
    # cleared the relevance floor sits in one sector is the day the cap is
    # about to matter.
    latest_cycle = max((d["date"] for d in decisions if d["date"]), default=None)
    considered: dict[str, int] = {}
    for d in decisions:
        if d["date"] == latest_cycle:
            considered[d["sector"]] = considered.get(d["sector"], 0) + 1
    considered_mix = sorted(
        ({"sector": k, "count": v} for k, v in considered.items()),
        key=lambda x: (-x["count"], x["sector"]),
    )

    snapshot = {
        "generatedAt": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "paperOnly": True,
        "account": {
            "broker": "Alpaca paper",
            "equity": equity,
            "cash": cash,
            "startingEquity": STARTING_EQUITY,
            "pnl": equity - STARTING_EQUITY,
            "pnlPct": (equity / STARTING_EQUITY - 1) if STARTING_EQUITY else 0.0,
            "realised": realised,
            "reachable": bool(account),
        },
        "counts": {
            "openPositions": len(positions),
            "completedTrades": len(closed),
            "targetTrades": 20,
            "decisions": len(decisions),
            "cycles": len(cycle_dates),
            "quietDays": len(quiet),
            "newsItems": int(news_count),
            "emailsIn": int(emails_in),
            "reportsSent": int(reports_sent),
        },
        "compliance": {
            "largestPositionPct": (largest / equity) if equity else 0.0,
            "positionCapPct": f(policy.get("max_position_pct"), 0.10),
            "maxHoldingDays": int(policy.get("max_holding_days") or 3),
            "overdue": overdue,
            "cashPct": (cash / equity) if equity else 0.0,
            "cashFloorPct": f(policy.get("cash_floor_pct"), 0.05),
            "tradingPaused": bool(policy.get("trading_paused")),
            "sectorCapPct": f(policy.get("max_sector_pct"), 0.0),
            "bannedSectors": list(policy.get("banned_sectors") or []),
            "sectorExposure": sector_exposure,
            "largestSectorPct": max(
                (x["pct"] for x in sector_exposure), default=0.0
            ),
            "consideredMix": considered_mix,
            "consideredCycle": latest_cycle,
        },
        "mandate": {
            "version": mandate_row["version"] if mandate_row else 0,
            "origin": mandate_row["origin"] if mandate_row else "default",
            "policy": policy,
            "history": history,
        },
        "positions": positions,
        "closed": closed,
        "decisions": decisions,
        "sources": sources,
        "costs": {"today": cost_today, "total": cost_total, "byDay": cost_by_day},
        "families": families,
    }

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(snapshot, indent=2, default=str), encoding="utf-8")
    size = OUT.stat().st_size
    print(f"wrote {OUT} ({size:,} bytes)")
    print(f"  equity ${equity:,.2f}  open {len(positions)}  closed {len(closed)}  "
          f"decisions {len(decisions)}  sources {len(sources)}  families {len(families)}")
    print(f"  sectors {len(sector_exposure)} held, {len(considered_mix)} in the last cycle")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
