"""The hard rule gate.

Everything in this module is deterministic and has no network, no database and
no model behind it. That is the point. The model's job is judgement -- is this
news real, is it about this company, does it matter. This module's job is the
part of the pilot that must hold even if the model is wrong, confused, or being
fed a headline written specifically to manipulate it:

  R5  no single stock above its cap of the portfolio
  --  no single sector above its cap either, and no banned sector at all
  R6  never run out of cash
  R4  nothing held beyond the holding limit (enforced at sizing time by
      refusing to open what we cannot close)
  R8  below the conviction floor, no trade is the better trade
  R3  every position traces to one specific news item, with a URL

The gate runs *after* the model and can only ever reduce what gets traded. No
model output, and nothing inside a news article, can widen it.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from typing import Iterable, Mapping, Sequence

from anchorline.data.sectors import (
    UNCLASSIFIED,
    exposure_by_sector,
    normalise_sector,
)


@dataclass(frozen=True)
class PortfolioState:
    """What the broker says we have, right now."""

    equity: float
    cash: float
    positions: dict[str, float] = field(default_factory=dict)  # symbol -> market value
    new_positions_today: int = 0

    @property
    def concurrent(self) -> int:
        return len(self.positions)


@dataclass(frozen=True)
class Proposal:
    """One candidate trade: a model's read of one news item about one symbol."""

    symbol: str
    news_id: int
    news_url: str
    headline: str
    direction: str              # bullish | bearish | neutral
    subject_confirmed: bool
    subject_note: str
    conviction: float
    rationale: str
    key_risk: str = ""
    horizon_days: int = 3


@dataclass(frozen=True)
class GateOutcome:
    proposal: Proposal
    accepted: bool
    reason: str | None          # None iff accepted
    qty: int = 0
    price: float = 0.0
    notional: float = 0.0
    pct_of_portfolio: float = 0.0

    @property
    def action(self) -> str:
        return "buy" if self.accepted else "hold"


# Reasons are short, stable strings so the dashboard can group by them and
# Karthik can see *why* a quiet day was quiet.
R_PAUSED = "trading paused by mandate"
R_BANNED = "symbol banned by mandate"
R_NOT_SUBJECT = "news is not about this company"
R_NO_URL = "news item has no verifiable link"
R_DIRECTION = "news is not bullish for this symbol"
R_CONVICTION = "conviction below the mandate floor"
R_ALREADY_HELD = "already holding this symbol"
R_MAX_CONCURRENT = "at the concurrent position limit"
R_MAX_NEW = "at the daily new-position limit"
R_NO_PRICE = "no tradable price available"
R_CASH_FLOOR = "would breach the cash floor"
R_TOO_SMALL = "position would be smaller than one share"
R_POSITION_CAP = "position would exceed the per-stock cap"
R_BANNED_SECTOR = "sector banned by mandate"
R_SECTOR_CAP = "sector would exceed the sector cap"


def _f(mandate: dict, key: str, default: float) -> float:
    try:
        return float(mandate.get(key, default))
    except (TypeError, ValueError):
        return default


def _i(mandate: dict, key: str, default: int) -> int:
    try:
        return int(mandate.get(key, default))
    except (TypeError, ValueError):
        return default


def size_position(
    *,
    price: float,
    mandate: dict,
    portfolio: PortfolioState,
    sector_headroom: float | None = None,
) -> tuple[int, str | None]:
    """How many whole shares we may buy, or why we may buy none.

    Whole shares only: the protective bracket legs that let this thing run
    unattended overnight are not accepted by Alpaca on fractional quantities, so
    a position we cannot bracket is a position we do not open.

    Three independent ceilings, and we take the lowest:
      * the per-stock cap, as a fraction of total equity (R5)
      * the cash we may actually spend without crossing the floor (R6)
      * what is left under the sector cap, when sectors are known

    The sector ceiling trims rather than refuses. A mandate that allows 30% in
    one sector and already holds 27% should still be able to take a 3%
    position: refusing outright would make the cap behave like a ban the
    moment the book approached it, which is not what "no more than 30%" means.
    """
    if price <= 0:
        return 0, R_NO_PRICE

    equity = max(portfolio.equity, 0.0)
    if equity <= 0:
        return 0, R_CASH_FLOOR

    cap_value = _f(mandate, "max_position_pct", 0.10) * equity
    floor_value = _f(mandate, "cash_floor_pct", 0.05) * equity
    spendable = portfolio.cash - floor_value

    if spendable <= 0:
        return 0, R_CASH_FLOOR

    target = min(cap_value, spendable)
    if sector_headroom is not None:
        target = min(target, max(sector_headroom, 0.0))

    qty = math.floor(target / price)

    if qty < 1:
        # Three ways to be unable to buy one share, and they call for different
        # follow-ups: out of money, the sector is full, or the share is simply
        # too dear to hold inside the per-stock cap. Checked in that order
        # because the cash floor is the one that stops the whole cycle.
        if spendable < price:
            return 0, R_CASH_FLOOR
        if sector_headroom is not None and sector_headroom < price:
            return 0, R_SECTOR_CAP
        return 0, R_TOO_SMALL

    # Belt and braces: the floor division above cannot exceed the cap, but if a
    # mandate ever arrives with a nonsensical cap we refuse rather than round.
    if qty * price > cap_value + 1e-6:
        return 0, R_POSITION_CAP

    return qty, None


def sector_headroom(
    *,
    sector: str,
    mandate: dict,
    portfolio: PortfolioState,
    sectors: Mapping[str, str],
) -> float | None:
    """Money still available to this sector, or None when no cap applies."""
    cap_pct = _f(mandate, "max_sector_pct", 0.0)
    if cap_pct <= 0:
        return None
    held = exposure_by_sector(portfolio.positions, dict(sectors)).get(sector, 0.0)
    return cap_pct * max(portfolio.equity, 0.0) - held


def evaluate(
    proposal: Proposal,
    *,
    mandate: dict,
    portfolio: PortfolioState,
    price: float,
    sectors: Mapping[str, str] | None = None,
) -> GateOutcome:
    """Run one proposal through every rule, in order, and stop at the first no.

    ``sectors`` maps upper-case symbol to sector, for the proposal and for
    everything currently held. Omit it and the sector rules do not apply --
    this module stays pure and will not go and look the answer up itself. A
    symbol missing from the mapping counts as ``unclassified``, which is a
    real bucket with a real cap rather than a free pass.
    """

    def no(reason: str) -> GateOutcome:
        return GateOutcome(proposal=proposal, accepted=False, reason=reason, price=price)

    if mandate.get("trading_paused"):
        return no(R_PAUSED)

    banned = {str(s).upper() for s in (mandate.get("banned_symbols") or [])}
    if proposal.symbol.upper() in banned:
        return no(R_BANNED)

    sector = None
    if sectors is not None:
        sector = sectors.get(proposal.symbol.upper()) or UNCLASSIFIED
        banned_sectors = {
            normalise_sector(x) for x in (mandate.get("banned_sectors") or [])
        }
        if normalise_sector(sector) in banned_sectors:
            return no(R_BANNED_SECTOR)

    # R3/R9: a trade has to be checkable by a human who follows a link.
    if not (proposal.news_url or "").strip():
        return no(R_NO_URL)

    # The failure mode ingestion cannot catch: a story that merely *mentions*
    # the ticker -- the bank advising on someone else's deal, the index a
    # company sits in. The model is asked to confirm subjecthood explicitly, and
    # an unconfirmed subject is not tradable however exciting the headline.
    if not proposal.subject_confirmed:
        return no(R_NOT_SUBJECT)

    if proposal.direction != "bullish":
        return no(R_DIRECTION)

    if proposal.conviction < _f(mandate, "conviction_floor", 0.62):
        return no(R_CONVICTION)

    if proposal.symbol.upper() in {s.upper() for s in portfolio.positions}:
        return no(R_ALREADY_HELD)

    if portfolio.concurrent >= _i(mandate, "max_concurrent_positions", 8):
        return no(R_MAX_CONCURRENT)

    if portfolio.new_positions_today >= _i(mandate, "max_new_positions_per_day", 4):
        return no(R_MAX_NEW)

    headroom = None
    if sector is not None:
        headroom = sector_headroom(
            sector=sector, mandate=mandate, portfolio=portfolio, sectors=sectors
        )
        if headroom is not None and headroom <= 0:
            return no(R_SECTOR_CAP)

    qty, why_not = size_position(
        price=price,
        mandate=mandate,
        portfolio=portfolio,
        sector_headroom=headroom,
    )
    if why_not:
        return no(why_not)

    notional = qty * price
    return GateOutcome(
        proposal=proposal,
        accepted=True,
        reason=None,
        qty=qty,
        price=price,
        notional=round(notional, 2),
        pct_of_portfolio=round(notional / portfolio.equity, 4),
    )


def evaluate_batch(
    proposals: Iterable[Proposal],
    *,
    mandate: dict,
    portfolio: PortfolioState,
    prices: dict[str, float],
    sectors: Mapping[str, str] | None = None,
) -> tuple[list[GateOutcome], PortfolioState]:
    """Run a whole cycle's proposals, strongest first.

    Each acceptance consumes cash and a position slot, so the projection is
    carried forward between proposals. Without that, four proposals could each
    pass a 10% cap and together commit 40% of the book -- every one of them
    'within the rules' on its own.

    The same argument is what makes the sector cap worth having: three 9%
    positions in three different chipmakers break no per-stock rule and are
    one bet. Because sector exposure is derived from the carried-forward
    positions, each acceptance narrows the room left for the next.
    """
    ordered = sorted(proposals, key=lambda p: p.conviction, reverse=True)
    state = portfolio
    outcomes: list[GateOutcome] = []

    for proposal in ordered:
        outcome = evaluate(
            proposal,
            mandate=mandate,
            portfolio=state,
            price=prices.get(proposal.symbol.upper(), 0.0),
            sectors=sectors,
        )
        outcomes.append(outcome)

        if outcome.accepted:
            state = replace(
                state,
                cash=state.cash - outcome.notional,
                positions={**state.positions, proposal.symbol.upper(): outcome.notional},
                new_positions_today=state.new_positions_today + 1,
            )

    return outcomes, state


def unenforceable_rules(
    mandate: dict,
    *,
    sectors_enforced: bool = False,
    unclassified: Sequence[str] = (),
) -> list[str]:
    """Mandate fields this build cannot fully police, named out loud.

    A rule that is quietly ignored is worse than a rule that is openly absent:
    the first lets everyone believe it is being kept. The sector rules are now
    enforced, via SEC classifications, but "enforced" is not the same as
    "enforced over everything" -- some tickers have no SEC classification at
    all. Those are capped as a bucket of their own, and said out loud here,
    because a cap applied to a book you can only partly classify is worth
    having and worth being honest about.

    ``sectors_enforced`` is False by default so that any caller which has not
    resolved sectors keeps getting the old, accurate warning rather than a
    reassuring silence it did not earn.
    """
    unenforced = []
    has_cap = _f(mandate, "max_sector_pct", 0) > 0
    has_bans = bool(mandate.get("banned_sectors"))

    if not sectors_enforced:
        if has_cap:
            unenforced.append(
                "max_sector_pct: sectors were not resolved for this cycle, so the "
                "sector cap is not enforced by the gate"
            )
        if has_bans:
            unenforced.append(
                "banned_sectors: sectors were not resolved for this cycle, so sector "
                "bans are not enforced by the gate"
            )
        return unenforced

    if (has_cap or has_bans) and unclassified:
        shown = ", ".join(sorted(unclassified)[:6])
        more = len(unclassified) - 6
        unenforced.append(
            f"{len(unclassified)} symbol(s) have no SEC industry classification "
            f"({shown}{', and %d more' % more if more > 0 else ''}); they are "
            f"capped together as '{UNCLASSIFIED}' rather than excluded"
        )
    return unenforced
