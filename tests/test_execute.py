"""Tests for the execution layer's arithmetic.

The exit deadline and the bracket prices are the two calculations that, if
wrong, break a rule rather than merely lose money: R4 is a hard promise about
when a position is closed, and a crossed or inverted bracket leaves a position
with no working protection overnight. Both are pure functions here, so both can
be proved without a broker.
"""

from __future__ import annotations

import datetime as dt

import pytest

from anchorline.brain.execute import ExecutionError, bracket_prices, exit_deadline

D = dt.date

# A real fortnight from Alpaca's calendar: note the weekend gaps and the
# Christmas holiday on the 25th, which is exactly why this is not arithmetic.
CALENDAR = [
    D(2026, 12, 16), D(2026, 12, 17), D(2026, 12, 18),
    D(2026, 12, 21), D(2026, 12, 22), D(2026, 12, 23), D(2026, 12, 24),
    D(2026, 12, 28), D(2026, 12, 29), D(2026, 12, 30), D(2026, 12, 31),
]


# -- R4: three trading days, not three calendar days ------------------------

def test_three_trading_days_counts_the_entry_day_as_the_first():
    assert exit_deadline(CALENDAR, D(2026, 12, 16), 3) == D(2026, 12, 18)


def test_the_deadline_steps_over_a_weekend():
    # Enter Thursday the 17th: Thu, Fri, then Monday the 21st.
    assert exit_deadline(CALENDAR, D(2026, 12, 17), 3) == D(2026, 12, 21)


def test_the_deadline_steps_over_a_market_holiday():
    # Enter Wednesday the 23rd: the 24th is a trading day, the 25th is not,
    # so the third is Monday the 28th.
    assert exit_deadline(CALENDAR, D(2026, 12, 23), 3) == D(2026, 12, 28)


def test_a_one_day_mandate_exits_the_same_day():
    assert exit_deadline(CALENDAR, D(2026, 12, 16), 1) == D(2026, 12, 16)


def test_a_holding_limit_below_one_is_treated_as_one():
    # A malformed emailed mandate must not produce a deadline in the past.
    assert exit_deadline(CALENDAR, D(2026, 12, 16), 0) == D(2026, 12, 16)


def test_entering_on_a_non_trading_day_uses_the_next_open_session():
    # Saturday the 19th: the clock would stop this anyway, but the maths holds.
    assert exit_deadline(CALENDAR, D(2026, 12, 19), 3) == D(2026, 12, 23)


def test_a_deadline_past_the_end_of_the_calendar_clamps_to_the_last_known_day():
    assert exit_deadline(CALENDAR, D(2026, 12, 30), 5) == D(2026, 12, 31)


def test_no_trading_days_at_all_is_an_error_not_a_guess():
    with pytest.raises(ExecutionError):
        exit_deadline(CALENDAR, D(2027, 6, 1), 3)


# -- the bracket legs -------------------------------------------------------

def test_bracket_legs_straddle_the_reference_price():
    tp, sl = bracket_prices(100.0, take_profit_pct=0.06, stop_loss_pct=0.04)
    assert (tp, sl) == (106.0, 96.0)


def test_legs_are_rounded_to_cents():
    tp, sl = bracket_prices(33.333, take_profit_pct=0.06, stop_loss_pct=0.04)
    assert tp == 35.33 and sl == 32.0
    assert tp == round(tp, 2) and sl == round(sl, 2)


def test_the_target_is_always_above_the_stop():
    for price in (1.07, 9.99, 101.5, 3_500.0):
        tp, sl = bracket_prices(price, take_profit_pct=0.06, stop_loss_pct=0.04)
        assert tp > sl, price


def test_a_penny_stock_whose_legs_would_collapse_is_refused():
    # At $0.05 both legs round to the same cent; sending that would leave a
    # position with protection that cannot work.
    with pytest.raises(ExecutionError):
        bracket_prices(0.05, take_profit_pct=0.001, stop_loss_pct=0.001)


def test_a_wider_mandate_widens_both_legs():
    tp, sl = bracket_prices(200.0, take_profit_pct=0.10, stop_loss_pct=0.08)
    assert (tp, sl) == (220.0, 184.0)
