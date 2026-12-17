"""SEC EDGAR client.

EDGAR is the highest-trust source available to this pilot: it is the company
telling the regulator, under penalty of law, rather than anyone's report of it.
It needs no API key.

Two SEC rules this client respects:
  * a descriptive ``User-Agent`` identifying the client and a contact address,
  * no more than 10 requests a second.
"""

from __future__ import annotations

import datetime as dt
import re
import threading
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Iterator

import httpx
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from anchorline.config import get_settings

ATOM_NS = {"a": "http://www.w3.org/2005/Atom"}

# EDGAR only accepts these values for `count`; anything else is rejected outright.
ALLOWED_COUNTS = (10, 20, 30, 40, 50, 60, 70, 80, 90, 100, 500)

# "8-K - Acme Corp (0001234567) (Filer)"
TITLE_RE = re.compile(r"^(?P<form>[^\s]+)\s+-\s+(?P<company>.+?)\s+\((?P<cik>\d{4,10})\)")
ITEM_RE = re.compile(r"Item\s+(\d+\.\d+)\s*:\s*([^<]+)")

# What an 8-K item number means, and how materially it tends to move a stock.
# This is the difference between "a company filed something" and "a company
# announced something worth trading on".
EIGHT_K_ITEMS: dict[str, tuple[str, float]] = {
    "1.01": ("Entry into a material definitive agreement", 0.80),
    "1.02": ("Termination of a material definitive agreement", 0.70),
    "1.03": ("Bankruptcy or receivership", 0.95),
    "2.01": ("Completion of acquisition or disposition of assets", 0.85),
    "2.02": ("Results of operations and financial condition", 0.90),  # earnings
    "2.03": ("Creation of a direct financial obligation", 0.55),
    "2.04": ("Triggering events accelerating an obligation", 0.75),
    "2.05": ("Costs associated with exit or disposal activities", 0.65),
    "2.06": ("Material impairments", 0.80),
    "3.01": ("Notice of delisting or failure to satisfy a listing rule", 0.90),
    "3.02": ("Unregistered sale of equity securities", 0.60),
    "3.03": ("Material modification to rights of security holders", 0.60),
    "4.01": ("Changes in the registrant's certifying accountant", 0.75),
    "4.02": ("Non-reliance on previously issued financial statements", 0.95),
    "5.01": ("Changes in control of the registrant", 0.90),
    "5.02": ("Departure or election of directors or principal officers", 0.70),
    "5.03": ("Amendments to articles or bylaws; change in fiscal year", 0.30),
    "5.04": ("Temporary suspension of trading under employee benefit plans", 0.20),
    "5.05": ("Amendment to the code of ethics, or a waiver of it", 0.20),
    "5.06": ("Change in shell company status", 0.70),
    "5.07": ("Submission of matters to a vote of security holders", 0.25),
    "5.08": ("Shareholder director nominations", 0.25),
    "1.04": ("Mine safety -- reporting of shutdowns and violations", 0.25),
    "1.05": ("Material cybersecurity incident", 0.90),
    "6.01": ("ABS informational and computational material", 0.15),
    "6.02": ("Change of servicer or trustee", 0.20),
    "6.03": ("Change in credit enhancement or external support", 0.30),
    "6.04": ("Failure to make a required distribution", 0.70),
    "6.05": ("Securities Act updating disclosure", 0.20),
    "7.01": ("Regulation FD disclosure", 0.50),
    "8.01": ("Other events", 0.35),
    "9.01": ("Financial statements and exhibits", 0.15),
}


class EdgarError(RuntimeError):
    """An EDGAR request failed."""


@dataclass(frozen=True)
class Filing:
    form: str
    company: str
    cik: int
    url: str
    filed_at: dt.datetime
    accession: str
    items: tuple[tuple[str, str], ...] = field(default=())
    ticker: str | None = None

    @property
    def materiality(self) -> float:
        """Highest materiality among this filing's items, 0..1.

        A filing carrying several items is as interesting as its most
        interesting one, so this is a max rather than an average.
        """
        if not self.items:
            # Non-8-K forms: judge by the form itself.
            return {
                "4": 0.55,      # insider transaction
                "SC 13D": 0.85, # activist stake
                "SC 13G": 0.60, # passive stake
                "10-Q": 0.70,
                "10-K": 0.60,
            }.get(self.form, 0.30)
        return max(EIGHT_K_ITEMS.get(code, ("", 0.30))[1] for code, _ in self.items)

    @property
    def headline(self) -> str:
        if self.items:
            what = "; ".join(label for _, label in self.items)
            return f"{self.company}: {self.form} -- {what}"
        return f"{self.company}: {self.form} filed"


class _RateLimiter:
    """Simple spacing gate. The SEC's cap is 10 req/s across all your machines."""

    def __init__(self, per_second: float = 6.0) -> None:
        self._min_gap = 1.0 / per_second
        self._lock = threading.Lock()
        self._last = 0.0

    def wait(self) -> None:
        with self._lock:
            gap = time.monotonic() - self._last
            if gap < self._min_gap:
                time.sleep(self._min_gap - gap)
            self._last = time.monotonic()


class EdgarClient:
    BASE = "https://www.sec.gov"
    # Company metadata lives on a different host from the filing pages, and it
    # is the only place the SEC publishes a filer's industry classification.
    DATA = "https://data.sec.gov"

    def __init__(self, timeout: float = 30.0) -> None:
        ua = (get_settings().sec_user_agent or "").strip()
        if not ua or "FILL_IN" in ua:
            raise EdgarError(
                "SEC_USER_AGENT is not set. The SEC requires a descriptive "
                "User-Agent naming the client and a contact address, so it can "
                "reach you if this client's traffic causes a problem. Set it in .env."
            )
        self._ua = ua
        self._limiter = _RateLimiter()
        self._client = httpx.Client(
            timeout=timeout,
            headers={"User-Agent": ua, "Accept-Encoding": "gzip, deflate"},
            follow_redirects=True,
        )
        self._ticker_map: dict[int, str] | None = None
        self._cik_map: dict[str, int] | None = None

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "EdgarClient":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    @retry(
        reraise=True,
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=2, max=15),
        retry=retry_if_exception_type((httpx.TransportError, httpx.HTTPStatusError)),
    )
    def _get(self, url: str, **kw) -> httpx.Response:
        self._limiter.wait()
        r = self._client.get(url, **kw)
        if r.status_code == 429 or r.status_code >= 500:
            r.raise_for_status()
        if r.status_code >= 400:
            raise EdgarError(f"GET {url} -> {r.status_code}: {r.text[:300]}")
        return r

    # -- ticker mapping ----------------------------------------------------

    def ticker_for_cik(self, cik: int) -> str | None:
        """EDGAR identifies filers by CIK; we trade tickers."""
        if self._ticker_map is None:
            data = self._get(f"{self.BASE}/files/company_tickers.json").json()
            self._ticker_map = {
                int(row["cik_str"]): row["ticker"]
                for row in data.values()
                if row.get("cik_str") and row.get("ticker")
            }
        return self._ticker_map.get(cik)

    def cik_for_ticker(self, symbol: str) -> int | None:
        """The reverse of :meth:`ticker_for_cik`, off the same published file."""
        if self._cik_map is None:
            data = self._get(f"{self.BASE}/files/company_tickers.json").json()
            self._cik_map = {
                str(row["ticker"]).upper(): int(row["cik_str"])
                for row in data.values()
                if row.get("cik_str") and row.get("ticker")
            }
        return self._cik_map.get(symbol.strip().upper())

    # -- industry classification -------------------------------------------

    def classification(self, symbol: str) -> tuple[int, str, str] | None:
        """``(cik, sic, sic_description)`` for a ticker, or None if unlisted.

        The SEC assigns every filer a Standard Industrial Classification code.
        It is the only sector signal the pilot can reach without taking on a
        paid data vendor, and it comes from the same source, under the same
        User-Agent and the same rate limit, as everything else here.

        None is a real and common answer: the ticker file covers US filers, so
        an ADR, an ETF or a freshly listed shell may simply not be in it. The
        caller treats that as "unclassified" rather than retrying.
        """
        cik = self.cik_for_ticker(symbol)
        if cik is None:
            return None

        payload = self._get(f"{self.DATA}/submissions/CIK{cik:010d}.json").json()
        sic = str(payload.get("sic") or "").strip()
        if not sic:
            return None
        return cik, sic, str(payload.get("sicDescription") or "").strip()

    # -- filings -----------------------------------------------------------

    def recent_filings(self, form_type: str = "8-K", count: int = 100) -> Iterator[Filing]:
        """The newest filings of one form type, across all filers.

        EDGAR disseminates these within about a second of acceptance, which is
        why this is the fastest honest signal available to the pilot.
        """
        if count not in ALLOWED_COUNTS:
            count = min((c for c in ALLOWED_COUNTS if c >= count), default=100)

        r = self._get(
            f"{self.BASE}/cgi-bin/browse-edgar",
            params={
                "action": "getcurrent",
                "type": form_type,
                "company": "",
                "dateb": "",
                "owner": "include",
                "count": count,
                "output": "atom",
            },
        )

        try:
            root = ET.fromstring(r.text)
        except ET.ParseError as e:
            raise EdgarError(f"EDGAR returned unparseable atom: {e}") from e

        for entry in root.findall("a:entry", ATOM_NS):
            parsed = self._parse_entry(entry)
            if parsed is not None:
                yield parsed

    def _parse_entry(self, entry: ET.Element) -> Filing | None:
        def text(tag: str) -> str:
            el = entry.find(f"a:{tag}", ATOM_NS)
            return (el.text or "").strip() if el is not None else ""

        m = TITLE_RE.match(text("title"))
        if not m:
            return None

        link_el = entry.find("a:link", ATOM_NS)
        url = link_el.attrib.get("href", "") if link_el is not None else ""
        if not url:
            return None

        summary = text("summary")
        items = tuple(
            (code, " ".join(label.split()).rstrip(".,; "))
            for code, label in ITEM_RE.findall(summary)
        )

        updated = text("updated")
        try:
            filed_at = dt.datetime.fromisoformat(updated)
        except ValueError:
            filed_at = dt.datetime.now(dt.timezone.utc)

        accession = ""
        acc_match = re.search(r"accession-number=([\d-]+)", text("id"))
        if acc_match:
            accession = acc_match.group(1)

        cik = int(m.group("cik"))
        return Filing(
            form=m.group("form"),
            company=m.group("company").strip(),
            cik=cik,
            url=url,
            filed_at=filed_at,
            accession=accession,
            items=items,
            ticker=self.ticker_for_cik(cik),
        )
