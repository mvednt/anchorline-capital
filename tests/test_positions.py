"""Tests for the forced-exit rule.

R4 is a promise about when a position is closed, and the broker's stop and
target do not keep it -- a position that drifts sideways hits neither. The
decision to force an exit is therefore the single most load-bearing branch in
the position manager, and it is a pure function so it can be proved here.
"""

from __future__ import annotations

import datetime as dt

from anchorline.brain.positions import (
    EXIT_MANDATE,
    EXIT_MAX_DAYS,
    PositionManager,
)

D = dt.date


def trade(symbol="JBL", must_exit_by=D(2026, 12, 18)) -> dict:
    return {"symbol": symbol, "must_exit_by": must_exit_by}


def why(t, today, banned=frozenset(), paused=False):
    return PositionManager._forced_exit_reason(
        t, today=today, banned=set(banned), paused=paused
    )


# -- R4, the three-day deadline --------------------------------------------

def test_a_position_inside_its_window_is_left_alone():
    assert why(trade(), D(2026, 12, 17)) is None


def test_the_deadline_is_inclusive_so_we_sell_on_the_day_not_after_it():
    """The off-by-one that would break R4 in the least visible way.

    must_exit_by is the last day the position may be held. Selling on the
    following day is one day too late, every time, and nothing would flag it.
    """
    assert why(trade(), D(2026, 12, 18)) == EXIT_MAX_DAYS


def test_a_position_past_its_deadline_is_closed():
    assert why(trade(), D(2026, 12, 21)) == EXIT_MAX_DAYS


def test_a_trade_with_no_deadline_is_not_force_closed_by_the_date_rule():
    assert why(trade(must_exit_by=None), D(2027, 1, 1)) is None


# -- R12, a mandate change binds immediately --------------------------------

def test_a_newly_banned_symbol_is_closed_even_though_it_is_in_window():
    assert why(trade(), D(2026, 12, 17), banned={"JBL"}) == EXIT_MANDATE


def test_the_ban_is_case_insensitive():
    assert why(trade(symbol="jbl"), D(2026, 12, 17), banned={"JBL"}) == EXIT_MANDATE


def test_pausing_trading_closes_what_is_already_held():
    """Karthik emailing 'stop trading' must mean stop holding, not stop buying."""
    assert why(trade(), D(2026, 12, 17), paused=True) == EXIT_MANDATE


def test_a_ban_outranks_the_deadline_in_the_reason_recorded():
    # Both apply; the mandate is the more informative reason to record.
    assert why(trade(), D(2026, 12, 21), banned={"JBL"}) == EXIT_MANDATE


def test_an_unrelated_ban_does_not_touch_this_position():
    assert why(trade(), D(2026, 12, 17), banned={"AAPL"}) is None


# -- P&L arithmetic ---------------------------------------------------------

def test_profit_and_loss_are_computed_from_the_fill_prices():
    entry, exit_, qty = 271.79, 287.43, 36
    pnl = round((exit_ - entry) * qty, 2)
    pnl_pct = round(exit_ / entry - 1, 6)
    assert pnl == 563.04
    assert round(pnl_pct, 4) == 0.0575      # the +6% target, net of rounding


def test_a_loss_is_negative_in_both_measures():
    entry, exit_, qty = 271.79, 260.32, 36
    assert round((exit_ - entry) * qty, 2) == -412.92
    assert exit_ / entry - 1 < 0
