"""Tests for ingestion scoring.

Most cases here are real headlines taken from the live Alpaca feed, including
the ones that were misclassified on the first run. They are kept verbatim so a
future change to the patterns cannot quietly reintroduce the same mistake.
"""

from __future__ import annotations

import datetime as dt

import pytest

from anchorline.data.ingest import (
    classify_event,
    recency_factor,
    specificity_factor,
)

UTC = dt.timezone.utc


class TestClassifyEvent:
    @pytest.mark.parametrize(
        "headline,expected",
        [
            # -- observed false positives, now fixed ------------------------
            # Scored 0.744 as "earnings" on the first live run. It is an
            # announcement of a future earnings date, carrying no information
            # to trade on.
            ("UniFirst Corporation to Report First Quarter Fiscal 2027 Results "
             "on January 6, 2027", "scheduling"),
            # Scored as "clinical" (0.85) purely on the words "Clinical Trial".
            ("Oracle Collaborates with ObvioHealth for Clinical Trial Solutions",
             "contract"),
            # Scored as "clinical" on a bare "Approval" -- a utility licence.
            ("Bimergen Energy Subsidiary Receives Conditional Approval for Texas "
             "Retail Electric Provider", "regulatory"),

            # An adviser on someone else's deal: the event belongs to the
            # target, not to the bank whose ticker the feed tagged.
            ("Morgan Stanley & Co. LLC Serves as Financial Advisor in Reservoir "
             "Media Acquisition", "advisory_role"),
            ("Goldman Sachs acted as sole book-runner on the offering",
             "advisory_role"),

            # -- genuine events, which must keep their weight ---------------
            ("The Progressive Corporation Reports November 2026 Financial Results",
             "earnings"),
            ("Cellebrite Acquires Web Intelligence Firm Vetric", "m_and_a"),
            ("Bel Fuse Completes Acquisition of Remaining 20% Stake in Enercon",
             "m_and_a"),
            ("Barclays Downgrades TE Connectivity to Equalweight", "analyst"),
            ("Acme Pharma announces positive topline results from Phase 3 trial",
             "clinical"),
            ("Acme Corp files for Chapter 11 bankruptcy protection", "bankruptcy"),
            ("Nasdaq notifies Acme of listing standard deficiency", "delisting"),
            ("Acme raises full-year guidance after strong demand", "guidance"),
            ("Acme CFO to step down after eight years", "leadership"),
            ("SEC charges Acme executives over disclosure failures", "legal"),
            ("Acme announces $500 million share repurchase programme", "capital"),
            ("Acme prices $300 million convertible note offering", "offering"),
            ("Acme restates prior financial statements, cites material weakness",
             "restatement"),
        ],
    )
    def test_classification(self, headline: str, expected: str) -> None:
        name, _ = classify_event(headline)
        assert name == expected, f"{headline!r} -> {name}, expected {expected}"

    def test_scheduling_outranks_earnings_keywords(self) -> None:
        """A date announcement must score far below a real result."""
        _, scheduled = classify_event("Acme to report Q3 results on 5 November")
        _, actual = classify_event("Acme reports Q3 revenue up 24%")
        assert scheduled < 0.2
        assert actual > 0.8
        assert actual > scheduled * 4

    def test_advisory_role_scores_far_below_real_ma(self) -> None:
        """Advising on a deal must not score like doing one."""
        _, advisor = classify_event(
            "Morgan Stanley serves as financial advisor in the Reservoir Media acquisition"
        )
        _, principal = classify_event("Cellebrite Acquires Web Intelligence Firm Vetric")
        assert advisor < 0.2
        assert principal > 0.85

    def test_unknown_headline_falls_back(self) -> None:
        name, weight = classify_event("Acme Corp opens new office in Leeds")
        assert name == "general"
        assert weight == pytest.approx(0.30)


class TestRecency:
    def test_fresh_news_scores_full(self) -> None:
        now = dt.datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
        assert recency_factor(now, now) == pytest.approx(1.0)

    def test_half_life(self) -> None:
        now = dt.datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
        older = now - dt.timedelta(hours=18)
        assert recency_factor(older, now) == pytest.approx(0.5, abs=0.01)

    def test_stale_news_decays_hard(self) -> None:
        now = dt.datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
        assert recency_factor(now - dt.timedelta(hours=72), now) < 0.07

    def test_naive_timestamp_is_tolerated(self) -> None:
        now = dt.datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
        naive = dt.datetime(2026, 12, 16, 12, 0)
        assert recency_factor(naive, now) == pytest.approx(1.0)

    def test_future_timestamp_does_not_exceed_one(self) -> None:
        now = dt.datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
        ahead = now + dt.timedelta(hours=3)
        assert recency_factor(ahead, now) <= 1.0


class TestSpecificity:
    def test_single_symbol_is_most_actionable(self) -> None:
        assert specificity_factor(1) == 1.0

    def test_roundups_are_heavily_discounted(self) -> None:
        """A '12 stocks to watch' piece never argued for any one of them."""
        assert specificity_factor(12) <= 0.1
        assert specificity_factor(12) < specificity_factor(2) / 5

    def test_monotonically_decreasing(self) -> None:
        values = [specificity_factor(n) for n in range(1, 15)]
        assert values == sorted(values, reverse=True)

    def test_no_symbols_is_worthless(self) -> None:
        assert specificity_factor(0) == 0.0
