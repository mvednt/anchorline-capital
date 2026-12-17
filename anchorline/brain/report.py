"""The daily report.

Goes out before the US open, every trading day, including days when nothing was
bought (R14). The quiet days are the ones that need it most: a silent morning
is indistinguishable from a broken system, and "a trade without a good reason is
worse than no trade" only holds as a principle if somebody can see the reasons
not to have traded.

So the report leads with what was decided and why, not with performance. The
rejections carry their reasons, the positions carry their deadlines, and the
closed trades carry what the source that suggested them earned or lost in
standing. Everything in it can be checked against a link.
"""

from __future__ import annotations

import datetime as dt
import html as html_lib
from dataclasses import dataclass, field
from typing import Any


@dataclass
class ReportData:
    report_date: dt.date
    equity: float
    cash: float
    starting_equity: float
    open_positions: list[dict] = field(default_factory=list)
    closed_today: list[dict] = field(default_factory=list)
    accepted: list[dict] = field(default_factory=list)
    rejected: list[dict] = field(default_factory=list)
    source_moves: list[dict] = field(default_factory=list)
    cost_today: float = 0.0
    cost_total: float = 0.0
    trades_completed: int = 0
    mandate_version: int = 0
    mandate_changed: bool = False
    notes: list[str] = field(default_factory=list)

    @property
    def pnl(self) -> float:
        return self.equity - self.starting_equity

    @property
    def pnl_pct(self) -> float:
        return (self.equity / self.starting_equity - 1) if self.starting_equity else 0.0

    @property
    def quiet(self) -> bool:
        return not self.accepted


def gather(conn, *, report_date: dt.date, equity: float, cash: float,
           starting_equity: float = 100_000.0) -> ReportData:
    """Assemble the report from the database and the account."""
    data = ReportData(
        report_date=report_date, equity=equity, cash=cash,
        starting_equity=starting_equity,
    )

    mandate = conn.execute(
        "SELECT version, origin, created_at FROM mandate_versions "
        "ORDER BY version DESC LIMIT 1"
    ).fetchone()
    if mandate:
        data.mandate_version = mandate["version"]
        data.mandate_changed = (
            mandate["origin"] == "email"
            and mandate["created_at"].date() >= report_date - dt.timedelta(days=1)
        )

    data.open_positions = list(conn.execute(
        """
        SELECT t.symbol, t.qty, t.entry_price, t.entry_value, t.must_exit_by,
               t.take_profit_price, t.stop_loss_price, t.rationale,
               n.headline, n.url, s.name AS source_name
          FROM trades t
          JOIN news_items n ON n.id = t.news_id
          JOIN sources s ON s.id = n.source_id
         WHERE t.status = 'open'
         ORDER BY t.must_exit_by, t.symbol
        """
    ))

    data.closed_today = list(conn.execute(
        """
        SELECT t.symbol, t.qty, t.entry_price, t.exit_price, t.pnl, t.pnl_pct,
               t.exit_reason, n.headline, n.url, s.name AS source_name
          FROM trades t
          JOIN news_items n ON n.id = t.news_id
          JOIN sources s ON s.id = n.source_id
         WHERE t.status = 'closed' AND t.exit_at::date >= %s
         ORDER BY t.exit_at DESC
        """,
        (report_date - dt.timedelta(days=1),),
    ))

    decisions = list(conn.execute(
        """
        SELECT d.symbol, d.action, d.conviction, d.rationale, d.accepted,
               d.rejection_reason, n.headline, n.url, s.name AS source_name
          FROM decisions d
          JOIN news_items n ON n.id = d.news_id
          JOIN sources s ON s.id = n.source_id
         WHERE d.cycle_date = %s
         ORDER BY d.accepted DESC, d.conviction DESC
        """,
        (report_date,),
    ))
    data.accepted = [d for d in decisions if d["accepted"]]
    data.rejected = [d for d in decisions if not d["accepted"]]

    data.source_moves = list(conn.execute(
        """
        SELECT s.name, s.tier, s.learned_multiplier, s.trades_attributed,
               s.trades_won, w.effective_weight
          FROM sources s JOIN source_effective_weight w ON w.id = s.id
         WHERE s.trades_attributed > 0
         ORDER BY s.learned_multiplier DESC
        """
    ))

    row = conn.execute(
        "SELECT COALESCE(sum(amount_usd),0) AS t FROM costs WHERE day = %s",
        (report_date,),
    ).fetchone()
    data.cost_today = float(row["t"]) if row else 0.0
    row = conn.execute("SELECT COALESCE(sum(amount_usd),0) AS t FROM costs").fetchone()
    data.cost_total = float(row["t"]) if row else 0.0

    row = conn.execute(
        "SELECT count(*) AS n FROM trades WHERE status = 'closed'"
    ).fetchone()
    data.trades_completed = int(row["n"]) if row else 0

    return data


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------

def _money(v: float) -> str:
    return f"${v:,.2f}"


def _signed(v: float) -> str:
    return f"{'+' if v >= 0 else '−'}${abs(v):,.2f}"


def subject_line(d: ReportData) -> str:
    if d.quiet:
        head = "no new positions"
    elif len(d.accepted) == 1:
        head = f"1 new position ({d.accepted[0]['symbol']})"
    else:
        head = f"{len(d.accepted)} new positions"
    return (
        f"Anchorline pilot — {d.report_date:%a %d %b} — {head}, "
        f"{len(d.open_positions)} held, {_signed(d.pnl)}"
    )


def render_text(d: ReportData) -> str:
    L: list[str] = []
    add = L.append

    add(f"ANCHORLINE CAPITAL — DAILY REPORT — {d.report_date:%A %d %B %Y}")
    add("Paper trading account. No real money is invested in this pilot.")
    add("")
    add(f"  Account      {_money(d.equity)}   ({_signed(d.pnl)}, {d.pnl_pct:+.2%} "
        f"since the pilot opened)")
    add(f"  Cash         {_money(d.cash)}")
    add(f"  Held         {len(d.open_positions)} position(s)")
    add(f"  Completed    {d.trades_completed} trade(s) so far")
    add(f"  Run cost     {_money(d.cost_today)} today, {_money(d.cost_total)} to date")
    add(f"  Mandate      v{d.mandate_version}"
        + ("  ← changed by email since the last report" if d.mandate_changed else ""))
    add("")

    add("TODAY'S DECISIONS")
    add("-" * 68)
    if d.quiet:
        add("  Nothing was bought today.")
        add("")
        add("  This is a normal outcome, not a fault. The pilot buys only when a")
        add("  specific piece of news gives it a reason to, and today nothing")
        add("  cleared that bar.")
        # Only promise the list when there is one. A cycle that fell over
        # before it wrote any decision still produces a report -- deliberately,
        # since R14 wants one every day and a broken day is the day it matters
        # most -- and on that day the reassuring "every candidate is listed
        # below" would be followed by nothing at all. Saying plainly that the
        # cycle recorded nothing is the more useful sentence, and the only
        # honest one.
        if d.rejected:
            add("  Every candidate considered is listed below with the reason")
            add("  it was passed over.")
        else:
            add("  No candidate was recorded for today, so there is nothing to")
            add("  list. Either no news cleared the relevance filter, or the")
            add("  decision cycle did not complete -- the run log says which.")
    else:
        for a in d.accepted:
            add(f"  BUY {a['symbol']}  (conviction {float(a['conviction']):.2f})")
            for line in str(a["rationale"]).splitlines():
                add(f"      {line}")
            add("")
    add("")

    if d.rejected:
        add(f"CONSIDERED AND PASSED OVER ({len(d.rejected)})")
        add("-" * 68)
        for r in d.rejected:
            add(f"  {r['symbol']:<6} {float(r['conviction']):.2f}  {r['rejection_reason']}")
            add(f"         \"{str(r['headline'])[:88]}\"")
        add("")

    if d.open_positions:
        add("POSITIONS HELD")
        add("-" * 68)
        for p in d.open_positions:
            add(f"  {p['symbol']:<6} {p['qty']} sh @ {_money(float(p['entry_price'] or 0))}"
                f"   must exit by {p['must_exit_by']}")
            add(f"         target {_money(float(p['take_profit_price'] or 0))}  "
                f"stop {_money(float(p['stop_loss_price'] or 0))}  "
                f"(both held at the broker)")
            add(f"         why: \"{str(p['headline'])[:80]}\"")
            add(f"              {p['url']}")
        add("")

    if d.closed_today:
        add("CLOSED SINCE THE LAST REPORT")
        add("-" * 68)
        for c in d.closed_today:
            add(f"  {c['symbol']:<6} {_money(float(c['entry_price'] or 0))} → "
                f"{_money(float(c['exit_price'] or 0))}   "
                f"{_signed(float(c['pnl'] or 0))} ({float(c['pnl_pct'] or 0):+.2%})   "
                f"[{c['exit_reason']}]")
            add(f"         source: {c['source_name']}")
        add("")

    if d.source_moves:
        add("SOURCE TRUST")
        add("-" * 68)
        add("  Weights move as a source's calls are settled. A source whose stories")
        add("  led to losses counts for less next time.")
        for s in d.source_moves:
            add(f"  {s['name']:<22} tier {s['tier']}  weight "
                f"{float(s['effective_weight']):.3f}  "
                f"({s['trades_won']}/{s['trades_attributed']} settled in its favour)")
        add("")

    for note in d.notes:
        add(f"  note: {note}")
    if d.notes:
        add("")

    add("-" * 68)
    add("Sent automatically before the US open. Reply to this address to change")
    add("the pilot's conditions; the change is applied from the next cycle on.")
    return "\n".join(L)


def render_html(d: ReportData) -> str:
    e = html_lib.escape

    def rows(items, builder):
        return "".join(builder(i) for i in items)

    pnl_colour = "#1a7f37" if d.pnl >= 0 else "#b91c1c"

    if d.quiet:
        decisions = (
            '<p style="margin:0 0 10px"><strong>Nothing was bought today.</strong></p>'
            '<p style="margin:0;color:#555">This is a normal outcome, not a fault. '
            'The pilot buys only when a specific piece of news gives it a reason to, '
            'and today nothing cleared that bar. '
            + ('Every candidate considered is listed below with the reason it '
               'was passed over.' if d.rejected else
               'No candidate was recorded for today, so there is nothing to list. '
               'Either no news cleared the relevance filter, or the decision cycle '
               'did not complete \u2014 the run log says which.')
            + '</p>'
        )
    else:
        decisions = rows(d.accepted, lambda a: (
            f'<div style="margin:0 0 16px;padding:12px 14px;background:#f0f7ff;'
            f'border-left:3px solid #2563eb">'
            f'<div style="font-weight:600;font-size:15px">BUY {e(a["symbol"])}'
            f'<span style="font-weight:400;color:#555"> · conviction '
            f'{float(a["conviction"]):.2f}</span></div>'
            f'<div style="white-space:pre-wrap;margin-top:6px;color:#333">'
            f'{e(str(a["rationale"]))}</div></div>'
        ))

    def rejected_row(r):
        return (
            f'<tr><td style="padding:6px 10px;border-bottom:1px solid #eee;'
            f'font-weight:600">{e(r["symbol"])}</td>'
            f'<td style="padding:6px 10px;border-bottom:1px solid #eee;'
            f'text-align:right">{float(r["conviction"]):.2f}</td>'
            f'<td style="padding:6px 10px;border-bottom:1px solid #eee;color:#555">'
            f'{e(str(r["rejection_reason"] or ""))}</td></tr>'
        )

    def position_row(p):
        return (
            f'<tr><td style="padding:8px 10px;border-bottom:1px solid #eee;'
            f'font-weight:600">{e(p["symbol"])}</td>'
            f'<td style="padding:8px 10px;border-bottom:1px solid #eee">'
            f'{p["qty"]} @ {_money(float(p["entry_price"] or 0))}</td>'
            f'<td style="padding:8px 10px;border-bottom:1px solid #eee">'
            f'{_money(float(p["take_profit_price"] or 0))} / '
            f'{_money(float(p["stop_loss_price"] or 0))}</td>'
            f'<td style="padding:8px 10px;border-bottom:1px solid #eee">'
            f'{p["must_exit_by"]}</td>'
            f'<td style="padding:8px 10px;border-bottom:1px solid #eee">'
            f'<a href="{e(str(p["url"]))}" style="color:#2563eb">why</a></td></tr>'
        )

    def closed_row(c):
        colour = "#1a7f37" if float(c["pnl"] or 0) >= 0 else "#b91c1c"
        return (
            f'<tr><td style="padding:8px 10px;border-bottom:1px solid #eee;'
            f'font-weight:600">{e(c["symbol"])}</td>'
            f'<td style="padding:8px 10px;border-bottom:1px solid #eee">'
            f'{_money(float(c["entry_price"] or 0))} → '
            f'{_money(float(c["exit_price"] or 0))}</td>'
            f'<td style="padding:8px 10px;border-bottom:1px solid #eee;color:{colour};'
            f'font-weight:600">{_signed(float(c["pnl"] or 0))} '
            f'({float(c["pnl_pct"] or 0):+.2%})</td>'
            f'<td style="padding:8px 10px;border-bottom:1px solid #eee;color:#555">'
            f'{e(str(c["exit_reason"] or ""))}</td></tr>'
        )

    def source_row(s):
        return (
            f'<tr><td style="padding:6px 10px;border-bottom:1px solid #eee">'
            f'{e(s["name"])}</td>'
            f'<td style="padding:6px 10px;border-bottom:1px solid #eee">'
            f'tier {e(str(s["tier"]))}</td>'
            f'<td style="padding:6px 10px;border-bottom:1px solid #eee;'
            f'text-align:right">{float(s["effective_weight"]):.3f}</td>'
            f'<td style="padding:6px 10px;border-bottom:1px solid #eee;color:#555">'
            f'{s["trades_won"]}/{s["trades_attributed"]} in its favour</td></tr>'
        )

    def section(title, body):
        return (
            f'<h2 style="font-size:12px;letter-spacing:.08em;text-transform:uppercase;'
            f'color:#666;margin:28px 0 10px;font-weight:600">{title}</h2>{body}'
        )

    parts = [
        # The charset declaration is not decoration. Without it the report is
        # read as latin-1 and every en dash, arrow and middle dot in it turns
        # into mojibake -- which is most of the punctuation in the figures.
        '<!doctype html><html><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '</head><body style="margin:0;background:#fff">',
        f'<div style="font-family:-apple-system,Segoe UI,Roboto,sans-serif;'
        f'max-width:680px;margin:0 auto;padding:24px;color:#111;font-size:14px;'
        f'line-height:1.55">',
        f'<h1 style="font-size:19px;margin:0 0 2px">Anchorline Capital</h1>',
        f'<div style="color:#666;font-size:13px;margin-bottom:18px">'
        f'Daily report · {d.report_date:%A %d %B %Y} · paper account, no real money</div>',
    ]

    if d.mandate_changed:
        parts.append(
            '<div style="background:#fff8e1;border:1px solid #f0d58c;padding:10px 14px;'
            'border-radius:6px;margin-bottom:16px">The pilot\'s conditions were changed '
            f'by email. Mandate v{d.mandate_version} is in force from this cycle on.</div>'
        )

    parts.append(
        f'<table style="width:100%;border-collapse:collapse;background:#fafafa;'
        f'border:1px solid #eee;border-radius:6px"><tr>'
        f'<td style="padding:12px 14px"><div style="color:#666;font-size:11px;'
        f'text-transform:uppercase;letter-spacing:.06em">Account</div>'
        f'<div style="font-size:20px;font-weight:600">{_money(d.equity)}</div>'
        f'<div style="color:{pnl_colour};font-size:13px">{_signed(d.pnl)} '
        f'({d.pnl_pct:+.2%})</div></td>'
        f'<td style="padding:12px 14px"><div style="color:#666;font-size:11px;'
        f'text-transform:uppercase;letter-spacing:.06em">Held</div>'
        f'<div style="font-size:20px;font-weight:600">{len(d.open_positions)}</div>'
        f'<div style="color:#666;font-size:13px">{d.trades_completed} completed</div></td>'
        f'<td style="padding:12px 14px"><div style="color:#666;font-size:11px;'
        f'text-transform:uppercase;letter-spacing:.06em">Run cost today</div>'
        f'<div style="font-size:20px;font-weight:600">{_money(d.cost_today)}</div>'
        f'<div style="color:#666;font-size:13px">{_money(d.cost_total)} to date</div></td>'
        f'</tr></table>'
    )

    parts.append(section("Today's decisions", decisions))

    if d.rejected:
        parts.append(section(
            f"Considered and passed over ({len(d.rejected)})",
            '<table style="width:100%;border-collapse:collapse">'
            + rows(d.rejected, rejected_row) + "</table>",
        ))

    if d.open_positions:
        parts.append(section(
            "Positions held",
            '<table style="width:100%;border-collapse:collapse">'
            '<tr><th align="left" style="padding:6px 10px;font-size:11px;color:#666">'
            'Symbol</th><th align="left" style="padding:6px 10px;font-size:11px;'
            'color:#666">Entry</th><th align="left" style="padding:6px 10px;'
            'font-size:11px;color:#666">Target / stop</th>'
            '<th align="left" style="padding:6px 10px;font-size:11px;color:#666">'
            'Exit by</th><th></th></tr>'
            + rows(d.open_positions, position_row) + "</table>",
        ))

    if d.closed_today:
        parts.append(section(
            "Closed since the last report",
            '<table style="width:100%;border-collapse:collapse">'
            + rows(d.closed_today, closed_row) + "</table>",
        ))

    if d.source_moves:
        parts.append(section(
            "Source trust",
            '<p style="margin:0 0 8px;color:#555">Weights move as a source\'s calls '
            'are settled. A source whose stories led to losses counts for less.</p>'
            '<table style="width:100%;border-collapse:collapse">'
            + rows(d.source_moves, source_row) + "</table>",
        ))

    parts.append(
        '<div style="margin-top:30px;padding-top:14px;border-top:1px solid #eee;'
        'color:#888;font-size:12px">Sent automatically before the US open. Reply to '
        'this address to change the pilot\'s conditions; the change is applied from '
        'the next cycle on. Paper trading only.</div></div></body></html>'
    )
    return "".join(parts)
