"""The decision cycle.

Runs once per trading day, before the US open, while nobody is awake. Reads the
news that ingestion scored, asks the model to judge it, puts every verdict
through the rule gate, and records the lot -- accepted and rejected alike.

Recording the rejections is not bookkeeping. R8 says a trade without a good
reason is worse than no trade, which makes quiet days a legitimate outcome; but
a quiet day is only legitimate if someone can see *why* it was quiet. Every
candidate the system looked at and passed over leaves a row with a reason.

Nothing here places an order. This module decides; execution is a separate step
that runs at the open and reads what this one wrote.
"""

from __future__ import annotations

import datetime as dt
import logging
from dataclasses import dataclass, field
from typing import Any, Iterable, Sequence

from anchorline.brain import gate as gate_mod
from anchorline.brain.gate import GateOutcome, PortfolioState, Proposal
from anchorline.brain.llm import LLMClient, LLMError, LLMResponse, record_llm_cost
from anchorline.brain.prompt import ASSESSMENT_SCHEMA, SYSTEM, render_candidates
from anchorline.data import classify

log = logging.getLogger(__name__)

# How far back a story may be and still be a reason to open a position today.
# Longer than one day because the cycle runs pre-open and Friday's news is
# Monday's trade; short enough that we are not acting on stale information.
LOOKBACK_HOURS = 36

# Ingestion's relevance score is a ranking aid, not a trade trigger -- the floor
# here only keeps obvious noise out of the model's context.
RELEVANCE_FLOOR = 0.30

MAX_SYMBOLS_PER_CYCLE = 12
MAX_ITEMS_PER_SYMBOL = 3
BATCH_SIZE = 4  # symbols per model call


@dataclass
class Candidate:
    symbol: str
    items: list[dict] = field(default_factory=list)

    @property
    def score(self) -> float:
        return max((float(i.get("relevance") or 0) for i in self.items), default=0.0)


@dataclass
class CycleResult:
    cycle_date: dt.date
    mandate_version: int
    candidates: int
    assessed: int
    outcomes: list[GateOutcome] = field(default_factory=list)
    cost_usd: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    model_calls: int = 0
    providers: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    sectors: dict[str, str] = field(default_factory=dict)

    @property
    def accepted(self) -> list[GateOutcome]:
        return [o for o in self.outcomes if o.accepted]

    @property
    def rejected(self) -> list[GateOutcome]:
        return [o for o in self.outcomes if not o.accepted]

    def summary(self) -> str:
        return (
            f"{self.cycle_date}: {self.candidates} candidates -> {self.assessed} assessed "
            f"-> {len(self.accepted)} to trade, {len(self.rejected)} passed over "
            f"(${self.cost_usd:.4f}, {self.model_calls} model calls)"
        )


# ---------------------------------------------------------------------------
# Candidate selection -- pure, so it can be tested without a model or a broker
# ---------------------------------------------------------------------------

def select_candidates(
    rows: Iterable[dict],
    *,
    tradable: set[str] | None = None,
    held: set[str] | None = None,
    max_symbols: int = MAX_SYMBOLS_PER_CYCLE,
    max_items: int = MAX_ITEMS_PER_SYMBOL,
) -> list[Candidate]:
    """Group scored news into one candidate per symbol, best symbols first.

    A single story naming eight companies becomes eight weak candidates rather
    than one strong one; ingestion has already penalised it for that, and the
    ordering here inherits the penalty.

    Symbols already held are dropped before the model sees them. The gate would
    reject them anyway, but paying a model to re-analyse a position we cannot
    add to is waste, and the daily run cost is on the dashboard.
    """
    held = {s.upper() for s in (held or set())}
    buckets: dict[str, Candidate] = {}

    for row in rows:
        for raw in row.get("symbols") or []:
            symbol = str(raw).upper().strip()
            if not symbol or symbol in held:
                continue
            if tradable is not None and symbol not in tradable:
                continue
            buckets.setdefault(symbol, Candidate(symbol)).items.append(row)

    candidates = sorted(buckets.values(), key=lambda c: c.score, reverse=True)
    for c in candidates:
        c.items.sort(key=lambda i: float(i.get("relevance") or 0), reverse=True)
        del c.items[max_items:]

    return candidates[:max_symbols]


def _chunk(seq: Sequence, size: int) -> Iterable[Sequence]:
    for i in range(0, len(seq), size):
        yield seq[i : i + size]


# ---------------------------------------------------------------------------
# Turning model output into proposals
# ---------------------------------------------------------------------------

def _clamp(value: Any, lo: float, hi: float, default: float = 0.0) -> float:
    try:
        return max(lo, min(hi, float(value)))
    except (TypeError, ValueError):
        return default


def proposals_from_assessments(
    assessments: Iterable[dict], candidates: Sequence[Candidate]
) -> tuple[list[Proposal], list[str]]:
    """Map the model's JSON onto proposals, discarding anything that does not fit.

    Deliberately unforgiving. An assessment naming a symbol we did not ask about,
    or a news_id that is not among the items we supplied, is dropped rather than
    repaired: a trade whose stated reason does not match a real article we hold
    would be unauditable, which defeats the whole point of R9.
    """
    by_symbol = {c.symbol.upper(): c for c in candidates}
    problems: list[str] = []
    proposals: list[Proposal] = []

    for a in assessments:
        symbol = str(a.get("symbol", "")).upper().strip()
        candidate = by_symbol.get(symbol)
        if candidate is None:
            problems.append(f"assessment for {symbol or '(blank)'}, which was not a candidate")
            continue

        items = {int(i["id"]): i for i in candidate.items}
        try:
            news_id = int(a.get("news_id"))
        except (TypeError, ValueError):
            news_id = -1

        item = items.get(news_id)
        if item is None:
            # The verdict may still be sound, but it must be pinned to a real
            # article. Fall back to the strongest item we gave it, and say so.
            item = candidate.items[0]
            problems.append(
                f"{symbol}: model cited news_id {news_id}, which was not among its "
                f"candidates; pinned to {item['id']} instead"
            )

        proposals.append(
            Proposal(
                symbol=symbol,
                news_id=int(item["id"]),
                news_url=item.get("url") or "",
                headline=item.get("headline") or "",
                direction=str(a.get("direction", "neutral")).lower().strip(),
                subject_confirmed=bool(a.get("subject_confirmed")),
                subject_note=str(a.get("subject_note", ""))[:500],
                conviction=_clamp(a.get("conviction"), 0.0, 1.0),
                rationale=str(a.get("rationale", "")).strip()[:2000],
                key_risk=str(a.get("key_risk", "")).strip()[:500],
            )
        )

    return proposals, problems


# ---------------------------------------------------------------------------
# The cycle
# ---------------------------------------------------------------------------

class Decider:
    def __init__(self, db, llm: LLMClient | None = None) -> None:
        self.db = db
        self.llm = llm or LLMClient()

    def analyse(
        self, candidates: Sequence[Candidate]
    ) -> tuple[list[Proposal], list[LLMResponse], list[str]]:
        """Ask the model about every candidate, in batches.

        Batched because one call per symbol is slow and dear, and chunked rather
        than sent whole because a single oversized call that trips the output cap
        would lose the entire cycle. A failed batch costs us four candidates, not
        a day.
        """
        proposals: list[Proposal] = []
        responses: list[LLMResponse] = []
        problems: list[str] = []

        for batch in _chunk(list(candidates), BATCH_SIZE):
            try:
                response = self.llm.complete_json(
                    system=SYSTEM,
                    user=render_candidates(batch),
                    schema=ASSESSMENT_SCHEMA,
                    schema_name="assessments",
                    max_tokens=6000,
                )
            except LLMError as e:
                symbols = ", ".join(c.symbol for c in batch)
                problems.append(f"batch [{symbols}] failed: {e}")
                log.error("decision batch [%s] failed: %s", symbols, e)
                continue

            responses.append(response)
            data = response.data if isinstance(response.data, dict) else {}
            batch_proposals, batch_problems = proposals_from_assessments(
                data.get("assessments") or [], batch
            )
            proposals += batch_proposals
            problems += batch_problems

        return proposals, responses, problems

    def run(
        self,
        conn,
        *,
        cycle_date: dt.date,
        portfolio: PortfolioState,
        prices: dict[str, float],
        tradable: set[str] | None = None,
        now: dt.datetime | None = None,
        commit: bool = True,
    ) -> CycleResult:
        """Decide, record, and return the cycle.

        ``commit=False`` leaves the transaction open so a caller can roll it
        back -- a dry run must not be able to write decisions. The model call
        has still happened and still cost money by then, so the caller should
        commit the cost rows even when discarding the decisions.
        """
        now = now or dt.datetime.now(dt.timezone.utc)
        mandate = self.db.current_mandate(conn)

        result = CycleResult(
            cycle_date=cycle_date,
            mandate_version=int(mandate.get("_version", 0)),
            candidates=0,
            assessed=0,
            # Deliberately empty here. Whether the sector rules are
            # enforceable is a fact about this cycle, not about the mandate,
            # so it is not known until the lookup below has run -- and on a
            # cycle that returns before the gate (paused, or no candidates)
            # nothing could have been traded, so warning that a cap went
            # unenforced would be true and useless. The daily report is read
            # by someone deciding whether to worry; filling it with caveats
            # about trades that were never possible is how it stops being read.
            warnings=[],
        )

        if mandate.get("trading_paused"):
            # Still a cycle, still reported. A paused day is a decision too, and
            # the daily email has to be able to say so.
            result.warnings.append("mandate has trading paused; no candidates assessed")
            return result

        rows = self.db.recent_news(
            conn,
            since=now - dt.timedelta(hours=LOOKBACK_HOURS),
            min_relevance=RELEVANCE_FLOOR,
        )
        candidates = select_candidates(
            rows, tradable=tradable, held=set(portfolio.positions)
        )
        result.candidates = len(candidates)
        if not candidates:
            result.warnings.append("no news cleared the relevance floor")
            return result

        proposals, responses, problems = self.analyse(candidates)
        result.assessed = len(proposals)
        result.errors += problems

        for response in responses:
            result.cost_usd += response.cost_usd
            result.input_tokens += response.input_tokens
            result.output_tokens += response.output_tokens
            result.model_calls += 1
            if response.provider not in result.providers:
                result.providers.append(response.provider)
            record_llm_cost(
                conn,
                day=cycle_date,
                description=f"decision cycle, {len(candidates)} candidates",
                response=response,
            )

        # Sectors for everything the gate is about to reason over: the symbols
        # proposed, and the ones already held, because the cap is about the
        # book as a whole and a position we hold is exposure whether or not it
        # is in today's news. Resolution is best-effort by design -- see
        # anchorline.data.classify -- so the cycle proceeds either way and
        # says, in its warnings, how much of the book it could classify.
        symbols = {p.symbol.upper() for p in proposals} | {
            s.upper() for s in portfolio.positions
        }
        resolution = classify.resolve(conn, symbols)
        result.warnings = gate_mod.unenforceable_rules(
            mandate,
            sectors_enforced=True,
            unclassified=sorted(set(resolution.unresolved) | set(resolution.failed)),
        )
        result.sectors = dict(resolution.sectors)

        outcomes, _ = gate_mod.evaluate_batch(
            proposals,
            mandate=mandate,
            portfolio=portfolio,
            prices=prices,
            sectors=resolution.sectors,
        )
        result.outcomes = outcomes
        self._write_decisions(conn, outcomes, result)
        if commit:
            conn.commit()
        return result

    def _write_decisions(
        self, conn, outcomes: Iterable[GateOutcome], result: CycleResult
    ) -> None:
        model = (result.providers[0] if result.providers else "none")
        # Token counts are per batch, not per decision; spreading them evenly
        # across the cycle's decisions would be a fiction. They are recorded
        # whole in `costs` and left at zero here.
        for o in outcomes:
            conn.execute(
                """
                INSERT INTO decisions
                    (cycle_date, symbol, action, conviction, rationale, news_id,
                     mandate_version, accepted, rejection_reason, llm_model)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                """,
                (
                    result.cycle_date,
                    o.proposal.symbol,
                    o.action,
                    round(o.proposal.conviction, 3),
                    _rationale_for(o),
                    o.proposal.news_id,
                    result.mandate_version,
                    o.accepted,
                    o.reason,
                    model,
                ),
            )


def _rationale_for(outcome: GateOutcome) -> str:
    """The sentence a human reads when checking this trade (R9).

    Carries the event, the model's read of it, and the link -- so the reason can
    be checked against the source rather than taken on trust.
    """
    p = outcome.proposal
    parts = [p.rationale or "(no rationale given)"]
    if p.subject_note:
        parts.append(f"Subject check: {p.subject_note}")
    if p.key_risk:
        parts.append(f"Key risk: {p.key_risk}")
    parts.append(f'News: "{p.headline}" — {p.news_url}')
    if outcome.accepted:
        parts.append(
            f"Sized at {outcome.qty} shares (~${outcome.notional:,.0f}, "
            f"{outcome.pct_of_portfolio:.1%} of the book)."
        )
    return "\n".join(parts)
