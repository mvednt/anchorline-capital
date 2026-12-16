"""News and filings ingestion.

Pulls from two feeds with very different characters:

  * **Alpaca news** -- broad, fast, and noisy. Measured on a 400-article sample:
    64% mention a symbol we can actually trade, and the publisher is recoverable
    only from the article URL.
  * **SEC EDGAR** -- narrow, slow-moving and authoritative. An 8-K's item number
    says what kind of event it is, which is a far better materiality signal than
    anything inferable from a headline.

Everything is scored on the way in, so the decision engine reads a ranked,
deduplicated, tradable-only list rather than doing triage itself.
"""

from __future__ import annotations

import datetime as dt
import logging
import re
from dataclasses import dataclass

from anchorline.io.alpaca import AlpacaClient
from anchorline.io.db import Database
from anchorline.io.edgar import EdgarClient

log = logging.getLogger(__name__)

UTC = dt.timezone.utc

# ---------------------------------------------------------------------------
# Event classification for free-text headlines.
#
# Ordered: the first pattern that matches wins, so the more decisive events are
# listed before the vaguer ones. "Acme acquires Beta after raising guidance"
# should classify as an acquisition, not as guidance.
# ---------------------------------------------------------------------------

EVENT_PATTERNS: list[tuple[str, str, float]] = [
    # FIRST, and deliberately so. A great many press releases merely announce
    # that something will be announced -- "to report Q1 results on 6 January",
    # "to present at a conference". They contain every keyword of the real event
    # and none of its information. Without this guard they score as earnings and
    # crowd out genuine news. Observed: UniFirst's "to Report First Quarter
    # Fiscal 2027 Results" scored 0.744 as earnings before this was added.
    ("scheduling",   r"\b(to report|will report|to announce|will announce|schedules?|"
                     r"to host|will host|to present|will present|to participate|"
                     r"conference call|webcast|investor day|save the date|"
                     r"announces? (the )?(date|timing)|to be held)\b", 0.12),

    # Also first. A bank advising on someone else's deal is not news about the
    # bank. Observed: "Morgan Stanley & Co. LLC Serves as Financial Advisor in
    # Reservoir Media Acquisition" scored 0.788 as M&A against ticker MS, where
    # the tradable event belongs to Reservoir Media.
    ("advisory_role", r"\b(serv(es|ed|ing)|act(s|ed|ing)) as\b[^.]{0,80}"
                      r"\b(financial advis\w+|legal advis\w+|advisor to|adviser to|"
                      r"counsel|underwriter|placement agent|fairness opinion|"
                      r"book-?runner)\b", 0.15),

    ("bankruptcy",   r"\b(bankrupt|chapter 11|chapter 7|insolven|liquidat|receivership)\b", 0.95),
    ("delisting",    r"\b(delist|deficiency letter|listing standard|suspend(ed)? trading)\b", 0.90),
    # "acquir\w+" matches acquire/acquires/acquired/acquiring but NOT
    # "acquisition", whose stem is "acquis". Press releases overwhelmingly say
    # "Completes Acquisition of", so the obvious-looking pattern missed most
    # real M&A.
    ("m_and_a",      r"\b(acquir\w*|acquisitio\w*|merger|merges|takeover|buyout|"
                     r"to be acquired|tender offer|definitive agreement to (buy|purchase))\b", 0.90),
    ("restatement",  r"\b(restat\w+|non-reliance|accounting (error|irregular)|material weakness)\b", 0.90),

    # Narrowed. A bare "approval" or "clinical trial" is not a drug readout:
    # "Oracle Collaborates ... for Clinical Trial Solutions" is a partnership,
    # and "Conditional Approval for Texas Retail Electric Provider" is a utility
    # licence. Both scored 0.85 as clinical news before this was tightened.
    ("clinical",     r"\b(fda|ema|mhra|phase [123]\b|pivotal trial|topline|"
                     r"breakthrough therapy|orphan drug|510\(k\)|pdufa|"
                     r"\bnda\b|\bbla\b|clinical trial (results?|data|readout))\b", 0.85),

    # Headlines say "Q3 revenue up 24%" far more often than "third quarter",
    # so matching on the literal word "quarter" alone missed most of them.
    ("earnings",     r"\b(q[1-4]|first|second|third|fourth)[- ]?(quarter|qtr)\b"
                     r"|\bearnings\b|\bresults\b"
                     r"|\bq[1-4]\b[^.]{0,60}\b(revenue|profit|loss|sales|income|eps|margin)\b"
                     r"|\breports?\b[^.]{0,40}\b(record )?(revenue|profit|loss|sales|income|eps)\b"
                     r"|\b(beats?|misses?|tops?)\b[^.]{0,30}\b(estimates?|expectations?|consensus)\b", 0.85),
    ("guidance",     r"\b(guidance|outlook|forecast)\b.*\b(rais\w+|cut|lower\w*|boost\w*|withdraw\w*)\b|"
                     r"\b(rais\w+|cuts?|lowers?)\b.*\bguidance\b", 0.80),
    ("legal",        r"\b(lawsuit|sues?|litigation|investigat\w+|probe|subpoena|settle(ment|s)?|sec charges)\b", 0.75),
    ("leadership",   r"\b(ceo|cfo|coo|chief executive|chief financial|president)\b.*"
                     r"\b(resign\w*|depart\w*|step\w* down|appoint\w*|names?|hires?|fired)\b", 0.70),
    ("offering",     r"\b(public offering|private placement|secondary offering|convertible note|dilut\w+)\b", 0.70),

    # Approvals, licences and clearances outside the drug context.
    ("regulatory",   r"\b(approval|approved|authoris\w+|authoriz\w+|clearance|licen[cs]e granted|"
                     r"regulatory (nod|green ?light))\b", 0.65),

    ("contract",     r"\b(contract|awarded|partnership|collaborat\w+|agreement|deal)\b", 0.65),
    ("analyst",      r"\b(upgrade[sd]?|downgrade[sd]?|price target|initiat\w+ coverage|"
                     r"overweight|underweight|equalweight)\b", 0.55),
    ("capital",      r"\b(dividend|buyback|repurchase|split)\b", 0.55),
    ("insider",      r"\b(insider|form 4|stock sale|sold shares|bought shares|purchases? \$)\b", 0.50),
]

_COMPILED = [(name, re.compile(pat, re.I), weight) for name, pat, weight in EVENT_PATTERNS]

DEFAULT_EVENT = ("general", 0.30)


def classify_event(text: str) -> tuple[str, float]:
    """Name the kind of event a headline describes, and how much it tends to matter."""
    for name, pattern, weight in _COMPILED:
        if pattern.search(text):
            return name, weight
    return DEFAULT_EVENT


def recency_factor(published_at: dt.datetime, now: dt.datetime, half_life_h: float = 18.0) -> float:
    """Decay by age. News the market has already digested is not an edge."""
    if published_at.tzinfo is None:
        published_at = published_at.replace(tzinfo=UTC)
    age_h = max(0.0, (now - published_at).total_seconds() / 3600.0)
    return 0.5 ** (age_h / half_life_h)


def specificity_factor(n_symbols: int) -> float:
    """A story about one company is actionable; a market round-up is not.

    Articles tagged with a long symbol list are usually index commentary or
    "10 stocks to watch" filler, and acting on them would mean picking a name
    the article never really argued for.
    """
    if n_symbols <= 0:
        return 0.0
    if n_symbols == 1:
        return 1.0
    if n_symbols == 2:
        return 0.85
    if n_symbols <= 4:
        return 0.60
    if n_symbols <= 8:
        return 0.30
    return 0.10


@dataclass
class IngestResult:
    fetched: int = 0
    stored: int = 0
    duplicates: int = 0
    dropped_untradable: int = 0
    dropped_no_url: int = 0

    def merge(self, other: "IngestResult") -> "IngestResult":
        return IngestResult(
            fetched=self.fetched + other.fetched,
            stored=self.stored + other.stored,
            duplicates=self.duplicates + other.duplicates,
            dropped_untradable=self.dropped_untradable + other.dropped_untradable,
            dropped_no_url=self.dropped_no_url + other.dropped_no_url,
        )

    def as_dict(self) -> dict:
        return {
            "fetched": self.fetched,
            "stored": self.stored,
            "duplicates": self.duplicates,
            "dropped_untradable": self.dropped_untradable,
            "dropped_no_url": self.dropped_no_url,
        }


class Ingestor:
    def __init__(
        self,
        db: Database,
        alpaca: AlpacaClient,
        edgar: EdgarClient | None = None,
    ) -> None:
        self.db = db
        self.alpaca = alpaca
        self.edgar = edgar
        self._tradable: set[str] | None = None

    @property
    def tradable(self) -> set[str]:
        if self._tradable is None:
            self._tradable = self.alpaca.get_tradable_symbols()
            log.info("tradable universe: %d symbols", len(self._tradable))
        return self._tradable

    # -- scoring -----------------------------------------------------------

    def _score(
        self,
        conn,
        *,
        url: str,
        event_weight: float,
        published_at: dt.datetime,
        n_symbols: int,
        now: dt.datetime,
        weights: dict[int, float],
    ) -> tuple[int, float]:
        """Relevance is the product of four independent judgements.

        A product, not a sum: a story that fails badly on any one of them --
        an untrusted publisher, a trivial event, stale, or about fifteen
        companies at once -- should not be rescued by scoring well on the rest.
        """
        source_id = self.db.resolve_source_id(conn, url)
        source_w = weights.get(source_id, 0.25)
        relevance = (
            source_w
            * event_weight
            * recency_factor(published_at, now)
            * specificity_factor(n_symbols)
        )
        return source_id, round(min(1.0, relevance), 3)

    # -- feeds -------------------------------------------------------------

    def ingest_alpaca_news(self, conn, lookback_hours: int = 24, max_items: int = 400) -> IngestResult:
        now = dt.datetime.now(UTC)
        start = now - dt.timedelta(hours=lookback_hours)
        weights = self.db.source_weights(conn)
        res = IngestResult()

        for art in self.alpaca.get_news(start=start, max_items=max_items, include_content=True):
            res.fetched += 1

            url = (art.get("url") or "").strip()
            if not url:
                res.dropped_no_url += 1
                continue

            symbols = [s for s in (art.get("symbols") or []) if s in self.tradable]
            if not symbols:
                res.dropped_untradable += 1
                continue

            headline = art.get("headline") or ""
            summary = art.get("summary") or ""
            event_type, event_w = classify_event(f"{headline} {summary}")

            published = art.get("created_at") or art.get("updated_at")
            published_at = (
                dt.datetime.fromisoformat(published.replace("Z", "+00:00"))
                if isinstance(published, str) else now
            )

            _, relevance = self._score(
                conn, url=url, event_weight=event_w, published_at=published_at,
                n_symbols=len(symbols), now=now, weights=weights,
            )

            news_id = self.db.insert_news(
                conn, feed="alpaca", external_id=str(art.get("id") or ""),
                headline=headline, summary=summary,
                content=(art.get("content") or None),
                url=url, symbols=symbols, published_at=published_at,
                event_type=event_type, relevance=relevance,
                raw={"source": art.get("source"), "author": art.get("author")},
            )
            if news_id:
                res.stored += 1
            else:
                res.duplicates += 1

        conn.commit()
        return res

    def ingest_edgar(self, conn, forms: tuple[str, ...] = ("8-K",), count: int = 100) -> IngestResult:
        if self.edgar is None:
            return IngestResult()

        now = dt.datetime.now(UTC)
        weights = self.db.source_weights(conn)
        res = IngestResult()

        for form in forms:
            for filing in self.edgar.recent_filings(form, count=count):
                res.fetched += 1

                if not filing.ticker or filing.ticker not in self.tradable:
                    res.dropped_untradable += 1
                    continue

                _, relevance = self._score(
                    conn, url=filing.url, event_weight=filing.materiality,
                    published_at=filing.filed_at, n_symbols=1, now=now, weights=weights,
                )

                event_type = filing.items[0][0] if filing.items else filing.form
                news_id = self.db.insert_news(
                    conn, feed="edgar", external_id=filing.accession,
                    headline=filing.headline,
                    summary="; ".join(f"Item {c}: {l}" for c, l in filing.items) or None,
                    url=filing.url, symbols=[filing.ticker],
                    published_at=filing.filed_at,
                    event_type=f"8-K {event_type}" if filing.items else filing.form,
                    relevance=relevance,
                    raw={"cik": filing.cik, "company": filing.company,
                         "items": [list(i) for i in filing.items]},
                )
                if news_id:
                    res.stored += 1
                else:
                    res.duplicates += 1

        conn.commit()
        return res

    # -- the cycle ---------------------------------------------------------

    def run(self, cycle_date: dt.date | None = None, lookback_hours: int = 24) -> IngestResult:
        cycle_date = cycle_date or dt.date.today()
        key = f"ingest:{cycle_date.isoformat()}:{dt.datetime.now(UTC):%H}"

        with self.db.connect() as conn:
            with self.db.job(conn, "ingest", key) as detail:
                if detail is None:
                    log.info("ingest already ran for %s -- skipping", key)
                    return IngestResult()

                news = self.ingest_alpaca_news(conn, lookback_hours=lookback_hours)
                filings = self.ingest_edgar(conn)
                total = news.merge(filings)

                detail.update(
                    {"alpaca": news.as_dict(), "edgar": filings.as_dict(),
                     "total": total.as_dict()}
                )
                return total
