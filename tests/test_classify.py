"""The sector cache, against a real Postgres.

What is being tested here is not the mapping -- that is pure and lives in
test_sectors.py -- but the three-way distinction the cache has to keep:

  * never looked up            -> ask
  * the SEC has no answer      -> remember that, and stop asking
  * the lookup failed          -> remember nothing, and ask again

Collapse the last two and you get one of two bad outcomes: a client that asks
the SEC about the same unlisted tickers forever, or a cache that has recorded
a network outage as a fact about a company. Neither shows up in a unit test
with a fake database, because the ON CONFLICT clause and the NOT NULL defaults
are the substance.
"""

from __future__ import annotations

import os
import uuid

import pytest

from anchorline.data import classify
from anchorline.data import sectors as sec
from anchorline.io.db import Database


def _database_configured() -> bool:
    if os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL"):
        return True
    try:
        from anchorline.config import get_settings

        return bool(get_settings().database_url)
    except Exception:
        return False


pytestmark = pytest.mark.skipif(
    not _database_configured(),
    reason="no DATABASE_URL in the environment or .env",
)


@pytest.fixture
def db():
    return Database(os.environ.get("TEST_DATABASE_URL") or None)


@pytest.fixture
def symbols(db):
    """Throwaway tickers, removed again when the test finishes.

    Named so they cannot collide with a real symbol: these rows live in the
    same table the pilot uses, and a leftover row claiming that AAPL is
    'unclassified' would quietly distort a later cap.
    """
    made = [f"ZZ{uuid.uuid4().hex[:6].upper()}" for _ in range(4)]
    yield made
    with db.connect() as conn:
        conn.execute("DELETE FROM symbol_sectors WHERE symbol = ANY(%s)", (made,))


class FakeSEC:
    """Stands in for EdgarClient, counting what it was asked."""

    def __init__(self, answers: dict, fail: set[str] | None = None) -> None:
        self.answers = answers
        self.fail = fail or set()
        self.asked: list[str] = []

    def classification(self, symbol: str):
        self.asked.append(symbol)
        if symbol in self.fail:
            raise RuntimeError("SEC is having a moment")
        return self.answers.get(symbol)


def test_a_classification_is_fetched_once_and_then_cached(db, symbols):
    a = symbols[0]
    sec_client = FakeSEC({a: (320193, "3571", "Electronic Computers")})

    with db.connect() as conn:
        first = classify.resolve(conn, [a], client=sec_client)
        assert first.sectors[a] == sec.TECHNOLOGY
        assert first.fetched == 1
        assert sec_client.asked == [a]
        conn.commit()

    with db.connect() as conn:
        second = classify.resolve(conn, [a], client=sec_client)

    assert second.sectors[a] == sec.TECHNOLOGY
    assert second.from_cache == 1
    assert sec_client.asked == [a], "the SEC was asked a second time"


def test_a_ticker_the_sec_does_not_know_is_remembered_as_unknown(db, symbols):
    """An ADR or an ETF must not be re-asked about on every cycle."""
    a = symbols[0]
    sec_client = FakeSEC({})  # returns None for everything

    with db.connect() as conn:
        first = classify.resolve(conn, [a], client=sec_client)
        assert first.sectors[a] == sec.UNCLASSIFIED
        assert first.unresolved == [a]
        conn.commit()

    with db.connect() as conn:
        second = classify.resolve(conn, [a], client=sec_client)

    assert second.from_cache == 1
    assert second.unresolved == [a], "a known-unknown should stay known"
    assert sec_client.asked == [a], "the SEC was asked about a known unknown again"


def test_a_failed_lookup_is_not_cached(db, symbols):
    """A network blip must not become a permanent fact about a company."""
    a = symbols[0]
    failing = FakeSEC({}, fail={a})

    with db.connect() as conn:
        first = classify.resolve(conn, [a], client=failing)
        assert first.sectors[a] == sec.UNCLASSIFIED
        assert first.failed == [a]
        assert first.fetched == 0
        conn.commit()

    working = FakeSEC({a: (1, "2834", "Pharmaceutical Preparations")})
    with db.connect() as conn:
        second = classify.resolve(conn, [a], client=working)
        conn.commit()

    assert working.asked == [a], "the retry never happened"
    assert second.sectors[a] == sec.HEALTH_CARE


def test_a_failure_does_not_stop_the_other_symbols_resolving(db, symbols):
    a, b = symbols[0], symbols[1]
    client = FakeSEC({b: (2, "6022", "State Commercial Banks")}, fail={a})

    with db.connect() as conn:
        out = classify.resolve(conn, [a, b], client=client)
        conn.commit()

    assert out.sectors[b] == sec.FINANCIALS
    assert out.sectors[a] == sec.UNCLASSIFIED
    assert out.failed == [a]


def test_resolution_reports_whether_it_covered_everything(db, symbols):
    a, b = symbols[0], symbols[1]
    client = FakeSEC({a: (1, "3571", "Electronic Computers"), b: (2, "2834", "Drugs")})

    with db.connect() as conn:
        full = classify.resolve(conn, [a, b], client=client)
        conn.commit()
    assert full.complete

    with db.connect() as conn:
        partial = classify.resolve(conn, [a, b, symbols[2]], client=FakeSEC({}))
        conn.commit()
    assert not partial.complete


def test_the_lookup_budget_is_not_exceeded_in_one_cycle(db, symbols):
    """A flood of new symbols must not turn one cycle into hundreds of requests."""
    client = FakeSEC({s: (1, "3571", "Electronic Computers") for s in symbols})

    with db.connect() as conn:
        out = classify.resolve(conn, symbols, client=client, max_lookups=2)
        conn.commit()

    assert len(client.asked) == 2
    assert len(out.failed) == len(symbols) - 2
    # The ones it could not reach this cycle are still answered, conservatively.
    assert all(out.sectors[s] for s in symbols)
    assert not out.complete


def test_nothing_asked_means_nothing_fetched(db):
    with db.connect() as conn:
        out = classify.resolve(conn, [], client=FakeSEC({}))
    assert out.sectors == {}
    assert out.complete
