"""Tests for candidate selection and the mapping of model output to proposals.

No model and no database: these are the parts of the cycle that must behave
predictably before any money-shaped decision is made, so they are pure
functions and tested as such.
"""

from __future__ import annotations

import datetime as dt

from anchorline.brain.decide import (
    Candidate,
    proposals_from_assessments,
    select_candidates,
)

NOW = dt.datetime(2026, 12, 17, 12, 0, tzinfo=dt.timezone.utc)


def news(id_: int, symbols, relevance: float, headline="h", url="https://e.test/x") -> dict:
    return {
        "id": id_,
        "headline": headline,
        "summary": "body",
        "url": url,
        "symbols": list(symbols),
        "published_at": NOW,
        "event_type": "earnings",
        "source_name": "Test Wire",
        "tier": "B",
        "effective_weight": 0.7,
        "relevance": relevance,
    }


# -- selection --------------------------------------------------------------

def test_one_candidate_per_symbol_ordered_by_best_story():
    rows = [
        news(1, ["AAA"], 0.40),
        news(2, ["BBB"], 0.90),
        news(3, ["AAA"], 0.80),
    ]
    got = select_candidates(rows)
    assert [c.symbol for c in got] == ["BBB", "AAA"]
    # AAA keeps both items, strongest first.
    assert [i["id"] for i in got[1].items] == [3, 1]


def test_a_story_naming_many_companies_becomes_many_candidates():
    got = select_candidates([news(1, ["AAA", "BBB", "CCC"], 0.5)])
    assert sorted(c.symbol for c in got) == ["AAA", "BBB", "CCC"]


def test_symbols_we_already_hold_never_reach_the_model():
    rows = [news(1, ["AAA"], 0.9), news(2, ["BBB"], 0.8)]
    got = select_candidates(rows, held={"aaa"})
    assert [c.symbol for c in got] == ["BBB"]


def test_untradable_symbols_are_dropped():
    rows = [news(1, ["AAA"], 0.9), news(2, ["NCC.B"], 0.95)]
    got = select_candidates(rows, tradable={"AAA"})
    assert [c.symbol for c in got] == ["AAA"]


def test_symbols_are_normalised_to_upper_case():
    got = select_candidates([news(1, [" aaa "], 0.5)])
    assert [c.symbol for c in got] == ["AAA"]


def test_candidate_and_item_counts_are_capped():
    rows = [news(i, [f"S{i}"], 0.5) for i in range(20)]
    rows += [news(100 + j, ["S0"], 0.9 - j * 0.01) for j in range(6)]
    got = select_candidates(rows, max_symbols=5, max_items=3)
    assert len(got) == 5
    assert all(len(c.items) <= 3 for c in got)


def test_empty_input_yields_no_candidates():
    assert select_candidates([]) == []


# -- mapping model output back onto real articles ---------------------------

def candidate(symbol="AAA", ids=(1,)) -> Candidate:
    return Candidate(symbol, [news(i, [symbol], 0.8) for i in ids])


def assessment(**over) -> dict:
    base = {
        "symbol": "AAA",
        "news_id": 1,
        "subject_confirmed": True,
        "subject_note": "the reporting company",
        "direction": "bullish",
        "conviction": 0.8,
        "rationale": "beat with figures",
        "key_risk": "guidance",
    }
    base.update(over)
    return base


def test_a_clean_assessment_becomes_a_proposal():
    props, problems = proposals_from_assessments([assessment()], [candidate()])
    assert problems == []
    assert len(props) == 1
    p = props[0]
    assert (p.symbol, p.news_id, p.direction, p.conviction) == ("AAA", 1, "bullish", 0.8)
    assert p.news_url == "https://e.test/x"


def test_an_assessment_for_a_symbol_we_never_asked_about_is_discarded():
    """A trade whose subject we did not select is a trade nobody can audit."""
    props, problems = proposals_from_assessments(
        [assessment(symbol="ZZZ")], [candidate()]
    )
    assert props == []
    assert problems and "not a candidate" in problems[0]


def test_a_hallucinated_news_id_is_pinned_to_a_real_article_and_reported():
    props, problems = proposals_from_assessments(
        [assessment(news_id=9999)], [candidate(ids=(1, 2))]
    )
    assert len(props) == 1
    assert props[0].news_id == 1           # pinned to the strongest real item
    assert problems and "9999" in problems[0]


def test_conviction_is_clamped_into_range():
    props, _ = proposals_from_assessments(
        [assessment(conviction=5.0), assessment(symbol="BBB", conviction=-2)],
        [candidate("AAA"), candidate("BBB")],
    )
    assert [p.conviction for p in props] == [1.0, 0.0]


def test_a_non_numeric_conviction_becomes_zero_rather_than_crashing():
    props, _ = proposals_from_assessments(
        [assessment(conviction="very high")], [candidate()]
    )
    assert props[0].conviction == 0.0


def test_direction_is_normalised_and_missing_fields_are_tolerated():
    props, _ = proposals_from_assessments(
        [{"symbol": "AAA", "news_id": 1, "direction": "BULLISH"}], [candidate()]
    )
    p = props[0]
    assert p.direction == "bullish"
    assert p.subject_confirmed is False     # absent means not confirmed
    assert p.conviction == 0.0
