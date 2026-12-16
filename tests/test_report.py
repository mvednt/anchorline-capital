"""Tests for the daily report.

R14 makes this a daily obligation, and the quiet days are the ones that matter:
a morning with no email is indistinguishable from a broken system, and "a trade
without a good reason is worse than no trade" only works as a principle if the
reasons not to have traded are visible.
"""

from __future__ import annotations

import datetime as dt

from anchorline.brain.report import ReportData, render_html, render_text, subject_line

D = dt.date(2026, 12, 18)


def data(**over) -> ReportData:
    base = dict(report_date=D, equity=100_161.41, cash=90_000.0,
                starting_equity=100_000.0)
    base.update(over)
    return ReportData(**base)


def decision(symbol="JBL", accepted=False, reason="conviction below the mandate floor"):
    return {
        "symbol": symbol, "action": "buy" if accepted else "hold",
        "conviction": 0.72, "rationale": "Beat on revenue with figures disclosed",
        "accepted": accepted, "rejection_reason": None if accepted else reason,
        "headline": "Jabil beats on Q1 revenue", "url": "https://e.test/1",
        "source_name": "Nasdaq",
    }


# -- a quiet day still gets a full report -----------------------------------

def test_a_quiet_day_is_reported_as_a_choice_not_a_failure():
    text = render_text(data(rejected=[decision()]))
    assert "Nothing was bought today" in text
    assert "normal outcome, not a fault" in text


def test_a_quiet_day_lists_every_reason_it_was_quiet():
    rejected = [decision("AAA"), decision("BBB", reason="news is not about this company")]
    text = render_text(data(rejected=rejected))
    assert "CONSIDERED AND PASSED OVER (2)" in text
    assert "news is not about this company" in text
    assert "AAA" in text and "BBB" in text


def test_the_subject_line_says_what_happened_without_opening_it():
    assert "no new positions" in subject_line(data())
    assert "1 new position (JBL)" in subject_line(data(accepted=[decision(accepted=True)]))
    assert "2 new positions" in subject_line(
        data(accepted=[decision("A", True), decision("B", True)])
    )


def test_the_subject_line_carries_the_running_profit():
    assert "+$161.41" in subject_line(data())
    assert "−$500.00" in subject_line(data(equity=99_500.0))


# -- the things a reader has to be able to check ----------------------------

def test_every_held_position_shows_its_deadline_and_its_link():
    positions = [{
        "symbol": "JBL", "qty": 36, "entry_price": 271.79, "entry_value": 9784.44,
        "must_exit_by": dt.date(2026, 12, 21), "take_profit_price": 287.43,
        "stop_loss_price": 260.32, "rationale": "r",
        "headline": "Jabil beats on Q1 revenue", "url": "https://e.test/1",
        "source_name": "Nasdaq",
    }]
    text = render_text(data(open_positions=positions))
    assert "must exit by 2026-12-21" in text
    assert "https://e.test/1" in text
    assert "$287.43" in text and "$260.32" in text


def test_a_closed_trade_reports_its_result_and_why_it_closed():
    closed = [{
        "symbol": "JBL", "qty": 36, "entry_price": 271.79, "exit_price": 276.27,
        "pnl": 161.41, "pnl_pct": 0.0165, "exit_reason": "max_holding_days",
        "headline": "h", "url": "https://e.test/1", "source_name": "Nasdaq",
    }]
    text = render_text(data(closed_today=closed))
    assert "max_holding_days" in text
    assert "+$161.41" in text


def test_a_mandate_changed_by_email_is_announced():
    html = render_html(data(mandate_changed=True, mandate_version=2))
    assert "changed" in html and "v2" in html


def test_the_daily_run_cost_is_always_shown():
    # R15: Karthik's view includes what a day of running this costs.
    text = render_text(data(cost_today=0.0179, cost_total=0.0567))
    assert "$0.02 today" in text and "$0.06 to date" in text


def test_the_report_says_it_is_paper_throughout():
    d = data()
    assert "No real money" in render_text(d)
    assert "no real money" in render_html(d)


# -- the encoding bug that made every figure unreadable ---------------------

def test_the_html_declares_utf8():
    """Without this the arrows and dashes in the figures render as mojibake."""
    html = render_html(data())
    assert '<meta charset="utf-8">' in html
    assert html.startswith("<!doctype html>")


def test_the_html_is_a_closed_document():
    assert render_html(data()).rstrip().endswith("</html>")


def test_headlines_are_escaped_rather_than_injected():
    rejected = [decision()]
    rejected[0]["headline"] = '<script>alert(1)</script>'
    rejected[0]["rejection_reason"] = "<b>bold</b>"
    html = render_html(data(rejected=rejected))
    assert "<script>" not in html
    assert "&lt;b&gt;bold&lt;/b&gt;" in html
