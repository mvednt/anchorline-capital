"""The run-once guard, against a real Postgres.

These are the only tests here that need a database. The guard's whole substance
is a partial unique index and an ON CONFLICT clause that has to match it, and
neither of those can be exercised by a fake -- a stub would just agree with
whatever the code believed. Skipped when DATABASE_URL is unset so the rest of
the suite still runs anywhere.
"""

from __future__ import annotations

import os
import uuid

import pytest

from anchorline.io.db import Database

def _database_configured() -> bool:
    """Is a database actually reachable-in-principle, by any route the app uses?

    Checking os.environ alone was wrong. The app reads its DSN through
    pydantic-settings, which loads .env; .env does not export to the
    environment. CI sets a real environment variable, so these passed there
    and skipped on every developer machine -- quietly, and with a reason
    ("needs a Postgres") that was false whenever .env had one. These five
    cover the guard that stops a second decision cycle re-buying a symbol the
    first already bought, so skipping them locally is exactly the wrong
    failure to hide.
    """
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
    """Prefer a throwaway database; fall back to the configured one.

    DATABASE_URL now points at the hosted pilot database, so without this the
    suite both writes to production and pays a round trip to us-east-1 for
    every statement -- 30 seconds instead of a fifth of one, which is the
    difference between running these tests and not bothering. CI sets
    DATABASE_URL to its own disposable Postgres, so it is unaffected.

        TEST_DATABASE_URL=postgresql://localhost:54410/anchorline pytest
    """
    return Database(os.environ.get("TEST_DATABASE_URL") or None)


@pytest.fixture
def key(db):
    """A unique idempotency key, removed again when the test finishes.

    These tests write to whatever DATABASE_URL names, and for this pilot that
    is the production database -- there is only one. job_runs is part of the
    audit record a human reads to see what the system did overnight, so test
    rows must not survive the test that made them.
    """
    k = f"test:{uuid.uuid4().hex[:12]}"
    yield k
    with db.connect() as conn:
        conn.execute("DELETE FROM job_runs WHERE idempotency_key = %s", (k,))


def test_first_claim_runs(db, key):
    with db.connect() as conn:
        with db.job(conn, "test", key) as claimed:
            assert claimed is not None


def test_second_claim_is_refused(db, key):
    """The double-fire case: cron firing twice must not run the job twice."""
    with db.connect() as conn:
        with db.job(conn, "test", key) as first:
            assert first is not None
        with db.job(conn, "test", key) as second:
            assert second is None


def test_failed_run_releases_its_key(db, key):
    """A failure must be retryable.

    The window runs while nobody is awake (R2), so an automatic retry is the
    only recovery there is. A guard that held the key after a crash would turn
    one timeout into a lost trading day.
    """
    with db.connect() as conn:
        with pytest.raises(RuntimeError):
            with db.job(conn, "test", key):
                raise RuntimeError("simulated timeout")

        with db.job(conn, "test", key) as retry:
            assert retry is not None, "a failed run is still holding its key"


def test_failure_is_still_recorded(db, key):
    """Retryable is not the same as forgotten."""
    with db.connect() as conn:
        with pytest.raises(RuntimeError):
            with db.job(conn, "test", key):
                raise RuntimeError("simulated timeout")

        row = conn.execute(
            "SELECT status, error FROM job_runs "
            " WHERE idempotency_key = %s AND status = 'failed'",
            (key,),
        ).fetchone()
        assert row is not None
        assert "simulated timeout" in row["error"]


def test_detail_is_stored_on_success(db, key):
    with db.connect() as conn:
        with db.job(conn, "test", key) as claimed:
            claimed.update(candidates=7, accepted=2)

        row = conn.execute(
            "SELECT status, detail FROM job_runs WHERE idempotency_key = %s",
            (key,),
        ).fetchone()
        assert row["status"] == "succeeded"
        assert row["detail"] == {"candidates": 7, "accepted": 2}
