"""Tests for sector classification and the sector rules in the gate.

Two halves, tested separately because they fail differently.

The mapping is pure arithmetic on a string and is tested exhaustively on the
cases that carry judgement -- the overrides, where a four-digit code means
something other than its two-digit group. Those are the lines most likely to
be edited later by someone who has not read the reasoning, and a wrong edit
would silently relabel part of the book.

The gate rules are tested for the thing the cap exists to prevent: several
positions, each individually legal, that together are one bet. That is not a
hypothetical. Three chipmakers at 9% apiece break no per-stock rule.
"""

from __future__ import annotations

import pytest

from anchorline.brain import gate as g
from anchorline.brain.gate import PortfolioState, Proposal
from anchorline.data import sectors as sec

MANDATE = {
    "max_position_pct": 0.10,
    "cash_floor_pct": 0.05,
    "max_new_positions_per_day": 4,
    "max_concurrent_positions": 8,
    "max_sector_pct": 0.30,
    "conviction_floor": 0.62,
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


# --------------------------------------------------------------------------
# the mapping
# --------------------------------------------------------------------------

@pytest.mark.parametrize(
    "sic,expected",
    [
        # Real codes, read off real filers during the build.
        ("3577", sec.TECHNOLOGY),               # Palo Alto Networks
        ("3716", sec.CONSUMER_DISCRETIONARY),   # Thor Industries, motor homes
        ("3672", sec.TECHNOLOGY),               # Jabil, printed circuit boards
        ("4899", sec.COMMUNICATION_SERVICES),   # Iridium
        ("7372", sec.TECHNOLOGY),               # Cellebrite, prepackaged software
        # Each of these sits inside a two-digit group that means something
        # else. They are the reason the table is not simply two-digit.
        ("2834", sec.HEALTH_CARE),              # drugs, inside chemicals
        ("2821", sec.MATERIALS),                # plastics, the group's default
        ("6798", sec.REAL_ESTATE),              # REIT, inside holding offices
        ("6022", sec.FINANCIALS),               # state bank, the group's default
        ("8731", sec.HEALTH_CARE),              # biological research, inside services
        ("8711", sec.INDUSTRIALS),              # engineering, the group's default
        ("3841", sec.HEALTH_CARE),              # surgical instruments
        ("3826", sec.TECHNOLOGY),               # lab analytical instruments
        ("3523", sec.INDUSTRIALS),              # farm machinery, not computers
        ("7311", sec.COMMUNICATION_SERVICES),   # advertising, inside business services
        ("5912", sec.CONSUMER_STAPLES),         # drug stores, inside misc retail
        ("1311", sec.ENERGY),
        ("4911", sec.UTILITIES),
    ],
)
def test_sic_codes_map_to_the_intended_sector(sic, expected):
    assert sec.sector_for_sic(sic) == expected


@pytest.mark.parametrize("value", [None, "", "   ", "abcd", 9995, "9999"])
def test_unknown_codes_are_unclassified_rather_than_guessed(value):
    assert sec.sector_for_sic(value) == sec.UNCLASSIFIED


def test_short_codes_are_padded_not_misread():
    # "73" is the business services group; it must not match "7" or fall
    # through to unclassified.
    assert sec.sector_for_sic("73") == sec.sector_for_sic("7300")
    assert sec.sector_for_sic(737) == sec.TECHNOLOGY


@pytest.mark.parametrize(
    "written,expected",
    [
        ("Tech", sec.TECHNOLOGY),
        ("  TECHNOLOGY  ", sec.TECHNOLOGY),
        ("information technology", sec.TECHNOLOGY),
        ("health-care", sec.HEALTH_CARE),
        ("Health_Care", sec.HEALTH_CARE),
        ("Oil and Gas", sec.ENERGY),
        ("REITs", sec.REAL_ESTATE),
        ("consumer cyclical", sec.CONSUMER_DISCRETIONARY),
    ],
)
def test_a_human_written_sector_name_is_matched(written, expected):
    """R12: a mandate emailed in prose has to match the names used in code.

    An email that bans "Tech" and silently matches nothing is precisely the
    accepted-then-ignored failure this whole feature exists to remove.
    """
    assert sec.normalise_sector(written) == expected


def test_exposure_counts_unknown_symbols_rather_than_dropping_them():
    held = {"PANW": 5_000.0, "CLBT": 3_000.0, "WEIRD": 1_000.0}
    known = {"PANW": sec.TECHNOLOGY, "CLBT": sec.TECHNOLOGY}
    assert sec.exposure_by_sector(held, known) == {
        sec.TECHNOLOGY: 8_000.0,
        sec.UNCLASSIFIED: 1_000.0,
    }


# --------------------------------------------------------------------------
# the gate
# --------------------------------------------------------------------------

def test_a_banned_sector_is_refused():
    mandate = {**MANDATE, "banned_sectors": ["technology"]}
    out = g.evaluate(
        proposal(symbol="PANW"),
        mandate=mandate,
        portfolio=FLAT,
        price=100.0,
        sectors={"PANW": sec.TECHNOLOGY},
    )
    assert not out.accepted
    assert out.reason == g.R_BANNED_SECTOR


def test_a_banned_sector_written_the_way_a_person_writes_it_is_still_refused():
    mandate = {**MANDATE, "banned_sectors": ["Tech"]}
    out = g.evaluate(
        proposal(symbol="PANW"),
        mandate=mandate,
        portfolio=FLAT,
        price=100.0,
        sectors={"PANW": sec.TECHNOLOGY},
    )
    assert out.reason == g.R_BANNED_SECTOR


def test_a_full_sector_refuses_outright():
    held = PortfolioState(
        equity=100_000.0, cash=60_000.0, positions={"OLD": 30_000.0}
    )
    out = g.evaluate(
        proposal(symbol="PANW"),
        mandate=MANDATE,
        portfolio=held,
        price=100.0,
        sectors={"OLD": sec.TECHNOLOGY, "PANW": sec.TECHNOLOGY},
    )
    assert not out.accepted
    assert out.reason == g.R_SECTOR_CAP


def test_a_nearly_full_sector_trims_rather_than_refusing():
    """30% allowed, 27% held: the remaining 3% is still a legal position.

    Refusing here would turn the cap into a ban as soon as the book came near
    it, which is not what "no more than 30%" means.
    """
    held = PortfolioState(
        equity=100_000.0, cash=60_000.0, positions={"OLD": 27_000.0}
    )
    out = g.evaluate(
        proposal(symbol="PANW"),
        mandate=MANDATE,
        portfolio=held,
        price=100.0,
        sectors={"OLD": sec.TECHNOLOGY, "PANW": sec.TECHNOLOGY},
    )
    assert out.accepted
    assert out.notional <= 3_000.0 + 1e-6
    assert out.qty == 30


def test_the_per_stock_cap_still_binds_when_the_sector_has_room():
    out = g.evaluate(
        proposal(symbol="PANW"),
        mandate=MANDATE,
        portfolio=FLAT,
        price=100.0,
        sectors={"PANW": sec.TECHNOLOGY},
    )
    assert out.accepted
    assert out.notional <= 10_000.0 + 1e-6, "10% per-stock cap was not applied"


def test_three_legal_positions_cannot_together_breach_the_sector_cap():
    """The reason the cap exists.

    Three chipmakers at 10% apiece break no per-stock rule and are one bet.
    Evaluated against a static snapshot each would pass; the batch has to
    carry the sector exposure forward the way it carries cash.
    """
    proposals = [
        proposal(symbol=s, news_id=i, conviction=0.9 - i * 0.01)
        for i, s in enumerate(["CHIP1", "CHIP2", "CHIP3", "CHIP4"])
    ]
    prices = {p.symbol: 100.0 for p in proposals}
    sectors = {p.symbol: sec.TECHNOLOGY for p in proposals}

    outcomes, final = g.evaluate_batch(
        proposals, mandate=MANDATE, portfolio=FLAT, prices=prices, sectors=sectors
    )
    spent = sum(o.notional for o in outcomes if o.accepted)

    assert spent <= 0.30 * 100_000 + 1e-6, "the book went past the sector cap"
    assert any(o.reason == g.R_SECTOR_CAP for o in outcomes), "nothing hit the cap"
    tech = sec.exposure_by_sector(final.positions, sectors)[sec.TECHNOLOGY]
    assert tech <= 30_000.0 + 1e-6


def test_spreading_across_sectors_is_not_blocked_by_the_sector_cap():
    """The cap must restrain concentration without preventing diversification."""
    names = ["TECHCO", "BANKCO", "DRUGCO", "OILCO"]
    proposals = [
        proposal(symbol=s, news_id=i, conviction=0.9) for i, s in enumerate(names)
    ]
    prices = {s: 100.0 for s in names}
    sectors = dict(
        zip(names, [sec.TECHNOLOGY, sec.FINANCIALS, sec.HEALTH_CARE, sec.ENERGY])
    )
    outcomes, _ = g.evaluate_batch(
        proposals, mandate=MANDATE, portfolio=FLAT, prices=prices, sectors=sectors
    )
    assert all(o.accepted for o in outcomes), [o.reason for o in outcomes]


def test_unclassified_symbols_are_capped_as_a_bucket_not_waved_through():
    """An unknown sector must not be an unlimited one."""
    names = [f"UNK{i}" for i in range(4)]
    proposals = [
        proposal(symbol=s, news_id=i, conviction=0.9 - i * 0.01)
        for i, s in enumerate(names)
    ]
    prices = {s: 100.0 for s in names}
    # Deliberately empty: nothing resolved, but the mapping is supplied, so
    # the gate knows it is meant to be applying sector rules.
    outcomes, _ = g.evaluate_batch(
        proposals, mandate=MANDATE, portfolio=FLAT, prices=prices, sectors={}
    )
    spent = sum(o.notional for o in outcomes if o.accepted)
    assert spent <= 0.30 * 100_000 + 1e-6
    assert any(o.reason == g.R_SECTOR_CAP for o in outcomes)


def test_without_a_sector_mapping_the_sector_rules_do_not_apply():
    """The gate stays pure: no mapping, no sector rules, and no lookup.

    This is what keeps a sector feed outage from becoming a trading outage.
    """
    held = PortfolioState(
        equity=100_000.0, cash=60_000.0, positions={"OLD": 40_000.0}
    )
    out = g.evaluate(
        proposal(symbol="PANW"),
        mandate={**MANDATE, "banned_sectors": ["technology"]},
        portfolio=held,
        price=100.0,
    )
    assert out.accepted


def test_a_zero_sector_cap_means_no_sector_ceiling():
    held = PortfolioState(
        equity=100_000.0, cash=90_000.0, positions={"OLD": 50_000.0}
    )
    out = g.evaluate(
        proposal(symbol="PANW"),
        mandate={**MANDATE, "max_sector_pct": 0},
        portfolio=held,
        price=100.0,
        sectors={"OLD": sec.TECHNOLOGY, "PANW": sec.TECHNOLOGY},
    )
    assert out.accepted


# --------------------------------------------------------------------------
# honesty about coverage
# --------------------------------------------------------------------------

def test_unresolved_sectors_are_still_reported_as_a_caveat():
    warnings = g.unenforceable_rules(
        MANDATE, sectors_enforced=True, unclassified=["AAA", "BBB"]
    )
    assert len(warnings) == 1
    assert "AAA" in warnings[0] and "BBB" in warnings[0]
    assert sec.UNCLASSIFIED in warnings[0]


def test_full_coverage_reports_nothing():
    assert g.unenforceable_rules(MANDATE, sectors_enforced=True) == []


def test_a_caller_that_resolved_no_sectors_still_gets_the_old_warning():
    """Defaulting to 'enforced' would be the dangerous default."""
    warnings = g.unenforceable_rules(MANDATE)
    assert len(warnings) == 1
    assert "max_sector_pct" in warnings[0]


def test_many_unclassified_symbols_are_summarised_not_listed_in_full():
    warnings = g.unenforceable_rules(
        MANDATE, sectors_enforced=True, unclassified=[f"S{i}" for i in range(20)]
    )
    assert "and 14 more" in warnings[0]
