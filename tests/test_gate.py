"""Tests for the hard rule gate.

These run with no model, no broker and no database. That is the whole argument
for the gate existing as a separate module: the rules that protect the account
can be proved on a laptop in a tenth of a second, and they stay proved whatever
the model does on the night.
"""

from __future__ import annotations

import pytest

from anchorline.brain import gate as g
from anchorline.brain.gate import PortfolioState, Proposal

MANDATE = {
    "max_position_pct": 0.10,
    "cash_floor_pct": 0.05,
    "max_holding_days": 3,
    "max_new_positions_per_day": 4,
    "max_concurrent_positions": 8,
    "max_sector_pct": 0.30,
    "conviction_floor": 0.62,
    "use_margin": False,
    "trading_paused": False,
    "banned_symbols": [],
    "banned_sectors": [],
}

FLAT = PortfolioState(equity=100_000.0, cash=100_000.0, positions={})


def proposal(**over) -> Proposal:
    base = dict(
        symbol="AAPL",
        news_id=1,
        news_url="https://example.com/story",
        headline="Apple beats on Q1 revenue",
        direction="bullish",
        subject_confirmed=True,
        subject_note="Apple is the reporting company",
        conviction=0.80,
        rationale="Revenue beat with figures disclosed",
        key_risk="Guidance may disappoint",
    )
    base.update(over)
    return Proposal(**base)


def ev(p, *, mandate=None, portfolio=FLAT, price=100.0):
    return g.evaluate(p, mandate=mandate or MANDATE, portfolio=portfolio, price=price)


# -- the happy path ---------------------------------------------------------

def test_a_good_proposal_is_accepted_and_sized_to_the_cap():
    out = ev(proposal())
    assert out.accepted and out.reason is None
    # 10% of 100k is 10k; at $100 that is exactly 100 shares.
    assert out.qty == 100
    assert out.notional == pytest.approx(10_000.0)
    assert out.pct_of_portfolio == pytest.approx(0.10)


def test_accepted_proposals_never_exceed_the_position_cap():
    # An awkward price must round down, never up.
    out = ev(proposal(), price=333.0)
    assert out.accepted
    assert out.qty == 30  # floor(10000/333) == 30
    assert out.notional <= 0.10 * FLAT.equity


# -- each rule, one at a time ----------------------------------------------

def test_paused_mandate_blocks_everything():
    out = ev(proposal(), mandate={**MANDATE, "trading_paused": True})
    assert not out.accepted and out.reason == g.R_PAUSED


def test_banned_symbol_is_refused_case_insensitively():
    out = ev(proposal(symbol="aapl"), mandate={**MANDATE, "banned_symbols": ["AAPL"]})
    assert not out.accepted and out.reason == g.R_BANNED


def test_a_proposal_without_a_link_is_refused():
    # R9: the reason has to be checkable by a human who follows the URL.
    out = ev(proposal(news_url="   "))
    assert not out.accepted and out.reason == g.R_NO_URL


def test_unconfirmed_subject_is_refused_however_strong_the_conviction():
    # The Morgan Stanley case: tagged MS, scores well, is about someone else.
    out = ev(proposal(symbol="MS", subject_confirmed=False, conviction=0.99))
    assert not out.accepted and out.reason == g.R_NOT_SUBJECT


@pytest.mark.parametrize("direction", ["bearish", "neutral", "", "BULLISH"])
def test_only_lowercase_bullish_trades(direction):
    out = ev(proposal(direction=direction))
    assert not out.accepted and out.reason == g.R_DIRECTION


def test_conviction_floor_is_exclusive_at_the_boundary():
    assert ev(proposal(conviction=0.62)).accepted
    out = ev(proposal(conviction=0.619))
    assert not out.accepted and out.reason == g.R_CONVICTION


def test_we_do_not_add_to_an_existing_position():
    held = PortfolioState(equity=100_000, cash=50_000, positions={"AAPL": 9_000})
    out = ev(proposal(), portfolio=held)
    assert not out.accepted and out.reason == g.R_ALREADY_HELD


def test_concurrent_position_limit():
    full = PortfolioState(
        equity=100_000, cash=20_000,
        positions={f"S{i}": 9_000 for i in range(8)},
    )
    out = ev(proposal(), portfolio=full)
    assert not out.accepted and out.reason == g.R_MAX_CONCURRENT


def test_daily_new_position_limit():
    state = PortfolioState(equity=100_000, cash=60_000, positions={}, new_positions_today=4)
    out = ev(proposal(), portfolio=state)
    assert not out.accepted and out.reason == g.R_MAX_NEW


def test_missing_price_is_refused_rather_than_guessed():
    out = ev(proposal(), price=0.0)
    assert not out.accepted and out.reason == g.R_NO_PRICE


# -- R6, the cash floor -----------------------------------------------------

def test_cash_floor_is_never_breached():
    # Only $6k cash against $100k equity: the floor reserves $5k, leaving $1k.
    thin = PortfolioState(equity=100_000, cash=6_000, positions={"X": 94_000})
    out = ev(proposal(), portfolio=thin, price=100.0)
    assert out.accepted
    assert out.notional <= 1_000.0
    assert thin.cash - out.notional >= 0.05 * thin.equity


def test_no_room_above_the_floor_means_no_trade():
    broke = PortfolioState(equity=100_000, cash=5_000, positions={"X": 95_000})
    out = ev(proposal(), portfolio=broke)
    assert not out.accepted and out.reason == g.R_CASH_FLOOR


def test_a_share_too_dear_for_the_remaining_cash_is_refused():
    thin = PortfolioState(equity=100_000, cash=5_500, positions={"X": 94_500})
    out = ev(proposal(), portfolio=thin, price=900.0)  # $500 spendable, share is $900
    assert not out.accepted and out.reason == g.R_CASH_FLOOR


def test_a_share_too_dear_for_the_position_cap_is_refused():
    small = PortfolioState(equity=5_000, cash=5_000, positions={})
    # Cap is $500; one share costs $900. Cash is ample, the cap is not.
    out = ev(proposal(), portfolio=small, price=900.0)
    assert not out.accepted and out.reason == g.R_TOO_SMALL


# -- the batch: rules that only bind across proposals -----------------------

def test_four_proposals_cannot_each_take_ten_percent_of_a_thin_book():
    """The failure the batch exists to stop.

    Each of these passes the 10% cap on its own. Evaluated against a static
    snapshot they would commit 40% of a book that only has 12% in cash.
    """
    thin = PortfolioState(equity=100_000, cash=12_000, positions={"HELD": 88_000})
    proposals = [
        proposal(symbol=s, news_id=i, conviction=0.9 - i * 0.01)
        for i, s in enumerate(["AAA", "BBB", "CCC", "DDD"])
    ]
    prices = {s: 100.0 for s in ["AAA", "BBB", "CCC", "DDD"]}

    outcomes, final = g.evaluate_batch(
        proposals, mandate=MANDATE, portfolio=thin, prices=prices
    )
    spent = sum(o.notional for o in outcomes if o.accepted)

    assert spent <= 12_000 - 5_000 + 1e-6, "spent past the cash floor"
    assert final.cash >= 0.05 * final.equity
    assert any(not o.accepted for o in outcomes), "nothing was turned away"


def test_batch_respects_the_daily_new_position_limit_in_aggregate():
    proposals = [
        proposal(symbol=f"S{i}", news_id=i, conviction=0.9) for i in range(6)
    ]
    prices = {f"S{i}": 50.0 for i in range(6)}
    outcomes, _ = g.evaluate_batch(
        proposals, mandate=MANDATE, portfolio=FLAT, prices=prices
    )
    assert len([o for o in outcomes if o.accepted]) == 4
    assert [o.reason for o in outcomes if not o.accepted] == [g.R_MAX_NEW] * 2


def test_batch_takes_the_strongest_conviction_first():
    proposals = [
        proposal(symbol="LOW", news_id=1, conviction=0.65),
        proposal(symbol="HIGH", news_id=2, conviction=0.95),
    ]
    # Only room for one.
    thin = PortfolioState(equity=100_000, cash=15_000, positions={"HELD": 85_000})
    outcomes, _ = g.evaluate_batch(
        proposals, mandate=MANDATE, portfolio=thin, prices={"LOW": 100.0, "HIGH": 100.0}
    )
    accepted = [o.proposal.symbol for o in outcomes if o.accepted]
    assert accepted[0] == "HIGH"


def test_batch_never_opens_the_same_symbol_twice():
    proposals = [
        proposal(symbol="AAPL", news_id=1, conviction=0.9),
        proposal(symbol="AAPL", news_id=2, conviction=0.8),
    ]
    outcomes, _ = g.evaluate_batch(
        proposals, mandate=MANDATE, portfolio=FLAT, prices={"AAPL": 100.0}
    )
    assert [o.accepted for o in outcomes] == [True, False]
    assert outcomes[1].reason == g.R_ALREADY_HELD


# -- honesty about what the gate cannot do ----------------------------------

def test_the_sector_cap_is_declared_unenforceable_rather_than_ignored():
    warnings = g.unenforceable_rules(MANDATE)
    assert any("max_sector_pct" in w for w in warnings)


def test_no_unenforceable_warning_when_the_sector_rules_are_off():
    assert g.unenforceable_rules({**MANDATE, "max_sector_pct": 0}) == []


# -- a mandate change must bind immediately ---------------------------------

def test_tightening_the_cap_by_email_takes_effect_at_once():
    """R12: Karthik emails a change; the system follows it from then on."""
    tightened = {**MANDATE, "max_position_pct": 0.02}
    out = ev(proposal(), mandate=tightened)
    assert out.accepted
    assert out.notional == pytest.approx(2_000.0)
    assert out.pct_of_portfolio == pytest.approx(0.02)


def test_a_mandate_with_a_missing_field_falls_back_rather_than_crashing():
    # An emailed change writes a whole policy; a malformed one must not take
    # the pilot down overnight.
    out = ev(proposal(), mandate={"conviction_floor": 0.5})
    assert out.accepted
    assert out.pct_of_portfolio == pytest.approx(0.10)  # the default cap held
