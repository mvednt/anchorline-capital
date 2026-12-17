"""Resolving symbols to sectors: the cache, the SEC, and what to do when neither answers.

:mod:`anchorline.data.sectors` is the pure half -- a SIC code in, a sector out,
forever the same. This is the half that has to deal with the world: a database
holding what was already looked up, an SEC that is usually up, and the handful
of tickers nobody classifies.

The distinction that matters here is between three different unknowns, because
treating them alike produces either a chatty client or a silently wrong cap:

  * **Not looked up yet** -- no row. Ask the SEC.
  * **The SEC has no classification** -- a row with ``unresolved``. An ADR, an
    ETF, a shell company, a filer missing from the published ticker file. Never
    ask again; the answer will not change this month.
  * **The lookup failed** -- network, rate limit, a 500. Write nothing, so the
    next cycle tries again. Caching a transient failure as a fact is how a
    cache quietly becomes wrong.

The first and third look identical from the outside and both yield
``unclassified`` for this cycle. Only the second is a conclusion.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Iterable, Protocol

from anchorline.data.sectors import UNCLASSIFIED, sector_for_sic

log = logging.getLogger(__name__)

# One cycle looks at a dozen candidates plus whatever is held. The ceiling is
# here so that a mandate change or a sudden flood of news can never turn one
# cycle into hundreds of SEC requests -- the rate limiter would keep it legal
# but it would still blow the job's timeout, which is the failure that actually
# bites at 11:10 UTC with nobody awake.
MAX_LOOKUPS_PER_CYCLE = 40


class _Classifier(Protocol):
    def classification(self, symbol: str) -> tuple[int, str, str] | None: ...


@dataclass
class Resolution:
    """What a resolve pass knew, and what it had to guess at."""

    sectors: dict[str, str] = field(default_factory=dict)
    from_cache: int = 0
    fetched: int = 0
    unresolved: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)

    @property
    def complete(self) -> bool:
        """True when every symbol asked about has a real sector.

        The gate uses this to decide whether it may claim the sector cap is
        enforced. A cap applied to a book it can only partly classify is still
        worth applying -- it is strictly better than nothing -- but saying so
        is the difference between a control and a comforting number.
        """
        return not self.unresolved and not self.failed


def load_cached(conn, symbols: Iterable[str]) -> dict[str, dict]:
    """Rows already held, keyed by upper-case symbol."""
    wanted = sorted({s.strip().upper() for s in symbols if s and s.strip()})
    if not wanted:
        return {}
    rows = conn.execute(
        "SELECT symbol, sector, sic, unresolved FROM symbol_sectors "
        "WHERE symbol = ANY(%s)",
        (wanted,),
    ).fetchall()
    return {r["symbol"]: dict(r) for r in rows}


def resolve(
    conn,
    symbols: Iterable[str],
    *,
    client: _Classifier | None = None,
    max_lookups: int = MAX_LOOKUPS_PER_CYCLE,
) -> Resolution:
    """Sectors for these symbols, reading the cache and filling the gaps.

    Writes what it learns, including the fact that the SEC had no answer. Never
    raises on a lookup failure: a sector feed that can stop the pilot deciding
    is a worse risk than one that occasionally returns ``unclassified``, since
    the gate's existing caps -- per stock, cash floor, position count -- hold
    regardless and the unclassified bucket is itself capped.
    """
    wanted = sorted({s.strip().upper() for s in symbols if s and s.strip()})
    out = Resolution()
    if not wanted:
        return out

    cached = load_cached(conn, wanted)
    for symbol in wanted:
        row = cached.get(symbol)
        if row is None:
            continue
        out.sectors[symbol] = row["sector"]
        out.from_cache += 1
        if row.get("unresolved"):
            out.unresolved.append(symbol)

    missing = [s for s in wanted if s not in cached]
    if not missing:
        return out

    if len(missing) > max_lookups:
        # Classify as many as the budget allows rather than none. The rest come
        # back unclassified this cycle and are picked up by the next one, which
        # starts with that much more already cached.
        log.warning(
            "sector lookup: %d symbols uncached, looking up %d this cycle",
            len(missing), max_lookups,
        )
        out.failed.extend(missing[max_lookups:])
        for symbol in missing[max_lookups:]:
            out.sectors[symbol] = UNCLASSIFIED
        missing = missing[:max_lookups]

    owns_client = client is None
    if owns_client:
        try:
            from anchorline.io.edgar import EdgarClient

            client = EdgarClient()
        except Exception as e:  # missing User-Agent, bad config
            log.warning("sector lookup unavailable: %s", e)
            for symbol in missing:
                out.sectors[symbol] = UNCLASSIFIED
                out.failed.append(symbol)
            return out

    try:
        for symbol in missing:
            try:
                found = client.classification(symbol)
            except Exception as e:
                # Transient by assumption. Nothing is written, so the next
                # cycle asks again instead of inheriting today's bad network.
                log.warning("sector lookup failed for %s: %s", symbol, e)
                out.sectors[symbol] = UNCLASSIFIED
                out.failed.append(symbol)
                continue

            if found is None:
                out.sectors[symbol] = UNCLASSIFIED
                out.unresolved.append(symbol)
                _store(conn, symbol, None, None, None, UNCLASSIFIED, unresolved=True)
                out.fetched += 1
                continue

            cik, sic, description = found
            sector = sector_for_sic(sic)
            out.sectors[symbol] = sector
            _store(conn, symbol, cik, sic, description, sector, unresolved=False)
            out.fetched += 1
    finally:
        if owns_client and hasattr(client, "close"):
            client.close()

    return out


def _store(
    conn, symbol: str, cik: int | None, sic: str | None,
    description: str | None, sector: str, *, unresolved: bool,
) -> None:
    conn.execute(
        """
        INSERT INTO symbol_sectors (symbol, cik, sic, sic_description, sector, unresolved)
        VALUES (%s, %s, %s, %s, %s, %s)
        ON CONFLICT (symbol) DO UPDATE SET
            cik = EXCLUDED.cik,
            sic = EXCLUDED.sic,
            sic_description = EXCLUDED.sic_description,
            sector = EXCLUDED.sector,
            unresolved = EXCLUDED.unresolved,
            fetched_at = now()
        """,
        (symbol, cik, sic, description, sector, unresolved),
    )
