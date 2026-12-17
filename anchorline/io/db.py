"""Database access.

Thin deliberately. The schema already enforces the pilot's rules -- a trade
cannot exist without its news event, a rejected decision cannot exist without a
reason -- so this layer's job is to pass data through honestly, not to re-check
what Postgres already guarantees.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
from contextlib import contextmanager
from typing import Any, Iterator

import psycopg
from psycopg.rows import dict_row

from anchorline.config import get_settings


class DatabaseError(RuntimeError):
    pass


# Strip the tracking junk that makes the same story look like two stories.
_TRACKING_PARAMS = re.compile(
    r"[?&](utm_[a-z]+|fbclid|gclid|mc_cid|mc_eid|ref|source)=[^&]*", re.I
)


def dedup_hash(headline: str, symbols: list[str], url: str) -> str:
    """Identify one story across feeds that each republish it.

    Keyed on the normalised headline plus the symbols it concerns, not the URL,
    because the same announcement reaches us from GlobeNewswire, MarketScreener
    and a retail portal under three different links. The URL is only a
    tiebreaker when there is no headline to speak of.
    """
    norm = re.sub(r"[^a-z0-9 ]+", "", headline.lower())
    norm = re.sub(r"\s+", " ", norm).strip()
    basis = f"{norm}|{','.join(sorted(symbols))}" if norm else url
    return hashlib.sha256(basis.encode("utf-8")).hexdigest()[:32]


def clean_url(url: str) -> str:
    return _TRACKING_PARAMS.sub("", (url or "").strip())


class Database:
    def __init__(self, dsn: str | None = None) -> None:
        self._dsn = dsn or get_settings().database_url
        if not self._dsn:
            raise DatabaseError(
                "DATABASE_URL is not set. Point it at a Postgres instance with "
                "db/migrations applied."
            )

    @contextmanager
    def connect(self) -> Iterator[psycopg.Connection]:
        with psycopg.connect(self._dsn, row_factory=dict_row) as conn:
            self._assert_utf8(conn)
            yield conn

    @staticmethod
    def _assert_utf8(conn: psycopg.Connection) -> None:
        """Refuse to run against a SQL_ASCII database.

        On such a connection psycopg hands back ``bytes`` for every text column
        instead of ``str``, because it cannot know the encoding. Headlines come
        from German, Swedish, Italian and Swiss publishers, so an encoding the
        driver cannot interpret would corrupt the very field a human has to read
        to check a trade. Better to fail at connect than to store rubbish.
        """
        encoding = conn.info.encoding
        if encoding.lower().replace("-", "") not in ("utf8", "utf_8"):
            raise DatabaseError(
                f"Database connection encoding is {encoding!r}, not UTF-8. "
                f"Recreate the database with UTF8 encoding "
                f"(initdb -E UTF8, or CREATE DATABASE ... ENCODING 'UTF8')."
            )

    # -- mandate -----------------------------------------------------------

    def current_mandate(self, conn: psycopg.Connection) -> dict[str, Any]:
        """The conditions in force right now.

        Read at the start of every cycle, never cached across cycles, because
        Karthik may have emailed a change since the last one.
        """
        row = conn.execute(
            "SELECT version, policy FROM mandate_versions "
            "ORDER BY version DESC LIMIT 1"
        ).fetchone()
        if not row:
            raise DatabaseError("No mandate version found -- run db/migrations/002_seed.sql")
        policy = dict(row["policy"])
        policy["_version"] = row["version"]
        return policy

    # -- sources -----------------------------------------------------------

    def resolve_source_id(self, conn: psycopg.Connection, url: str) -> int:
        row = conn.execute(
            "SELECT resolve_source_id(%s) AS id", (url,)
        ).fetchone()
        return row["id"]

    def source_weights(self, conn: psycopg.Connection) -> dict[int, float]:
        return {
            r["id"]: float(r["effective_weight"])
            for r in conn.execute("SELECT id, effective_weight FROM source_effective_weight")
        }

    # -- news --------------------------------------------------------------

    def insert_news(
        self,
        conn: psycopg.Connection,
        *,
        feed: str,
        headline: str,
        url: str,
        published_at: dt.datetime,
        symbols: list[str],
        summary: str | None = None,
        content: str | None = None,
        external_id: str | None = None,
        event_type: str | None = None,
        relevance: float | None = None,
        raw: dict | None = None,
    ) -> int | None:
        """Store one article. Returns its id, or None if we already had it.

        Deduplication is a database-level ON CONFLICT rather than a prior SELECT,
        so two ingest jobs racing each other cannot both insert the same story.
        """
        url = clean_url(url)
        if not url.strip():
            return None

        source_id = self.resolve_source_id(conn, url)
        row = conn.execute(
            """
            INSERT INTO news_items
                (feed, external_id, source_id, headline, summary, content, url,
                 symbols, published_at, event_type, relevance, dedup_hash, raw)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT (dedup_hash) DO NOTHING
            RETURNING id
            """,
            (
                feed, external_id, source_id, headline[:2000], summary, content, url,
                symbols, published_at, event_type, relevance,
                dedup_hash(headline, symbols, url),
                json.dumps(raw) if raw is not None else None,
            ),
        ).fetchone()
        return row["id"] if row else None

    def recent_news(
        self, conn: psycopg.Connection, since: dt.datetime, min_relevance: float = 0.0
    ) -> list[dict]:
        return list(
            conn.execute(
                """
                SELECT n.*, s.name AS source_name, s.tier,
                       w.effective_weight
                  FROM news_items n
                  JOIN sources s ON s.id = n.source_id
                  JOIN source_effective_weight w ON w.id = n.source_id
                 WHERE n.published_at >= %s
                   AND COALESCE(n.relevance, 0) >= %s
                 ORDER BY n.relevance DESC NULLS LAST, n.published_at DESC
                """,
                (since, min_relevance),
            )
        )

    # -- jobs --------------------------------------------------------------

    @contextmanager
    def job(self, conn: psycopg.Connection, name: str, key: str) -> Iterator[dict | None]:
        """Run a job once per idempotency key.

        Yields None if this job already ran -- GitHub Actions cron can double
        fire, and a second market-open execution would be a real problem rather
        than a cosmetic one.

        A *failed* run does not hold its key (migration 003). The window runs
        while nobody is awake, so a retry is the only recovery available, and a
        guard that blocked the retry along with the double-fire would cost more
        days than it saved. The failed row stays as the record of what happened.
        """
        row = conn.execute(
            """
            INSERT INTO job_runs (job_name, idempotency_key)
            VALUES (%s, %s)
            ON CONFLICT (idempotency_key) WHERE status <> 'failed' DO NOTHING
            RETURNING id
            """,
            (name, key),
        ).fetchone()
        conn.commit()

        if row is None:
            yield None
            return

        job_id = row["id"]
        detail: dict[str, Any] = {}
        try:
            yield detail
        except Exception as e:
            conn.rollback()
            conn.execute(
                "UPDATE job_runs SET status='failed', finished_at=now(), error=%s "
                "WHERE id=%s",
                (f"{type(e).__name__}: {e}"[:2000], job_id),
            )
            conn.commit()
            raise
        else:
            conn.execute(
                "UPDATE job_runs SET status='succeeded', finished_at=now(), detail=%s "
                "WHERE id=%s",
                (json.dumps(detail, default=str), job_id),
            )
            conn.commit()
