// The dashboard's only data source: a snapshot the pipeline writes.
//
// Imported, not fetched. That makes every page static at build time, so the
// site has no runtime dependency that can be asleep or rate limited when
// somebody opens the link. R16 is unforgiving about that.
import snapshot from "../data/snapshot.json";

// The shape is declared, not inferred from the file.
//
// Inferring it is tempting and wrong: TypeScript reads the types off whatever
// the snapshot happens to hold at build time, so an empty `positions` array
// becomes never[] and every field access on it fails to compile. The pilot has
// quiet days by design -- that is R8 -- so the build would break precisely on
// the days when nothing was bought. A dashboard that stops deploying on a
// quiet day is an R16 failure with a very confusing cause.

export interface SectorSlice { sector: string; value: number; pct: number; }
export interface SectorCount { sector: string; count: number; }

export interface Position {
  symbol: string; sector: string; qty: number; entryPrice: number; entryValue: number;
  mustExitBy: string | null; takeProfit: number; stopLoss: number;
  pctOfPortfolio: number; conviction: number; rationale: string | null;
  headline: string | null; url: string | null; source: string | null;
}
export interface ClosedTrade {
  symbol: string; sector: string; qty: number; entryPrice: number; exitPrice: number;
  pnl: number; pnlPct: number; reason: string | null;
  entryAt: string | null; exitAt: string | null;
  headline: string | null; url: string | null; source: string | null;
}
export interface Decision {
  date: string | null; symbol: string; sector: string;
  accepted: boolean; conviction: number;
  rejection: string | null; rationale: string | null;
  headline: string | null; url: string | null; source: string | null;
}
export interface Source {
  name: string; tier: string; baseWeight: number; learned: number;
  effective: number; attributed: number; won: number;
}
export interface Family {
  name: string; contact: string; sharePct: number; slug: string;
}
export interface MandateVersion {
  version: number; origin: string;
  changed: Record<string, { from: unknown; to: unknown; note?: string }>;
  rationale: string; at: string | null;
}
export interface CostDay {
  day: string; amount: number; inputTokens: number; outputTokens: number;
}
export interface Snapshot {
  generatedAt: string;
  paperOnly: boolean;
  account: {
    broker: string; equity: number; cash: number; startingEquity: number;
    pnl: number; pnlPct: number; realised: number; reachable: boolean;
  };
  counts: {
    openPositions: number; completedTrades: number; targetTrades: number;
    decisions: number; cycles: number; quietDays: number;
    newsItems: number; emailsIn: number; reportsSent: number;
  };
  compliance: {
    largestPositionPct: number; positionCapPct: number; maxHoldingDays: number;
    overdue: string[]; cashPct: number; cashFloorPct: number;
    tradingPaused: boolean;
    sectorCapPct: number; bannedSectors: string[];
    sectorExposure: SectorSlice[]; largestSectorPct: number;
    consideredMix: SectorCount[]; consideredCycle: string | null;
  };
  mandate: {
    version: number; origin: string;
    policy: Record<string, unknown>;
    history: MandateVersion[];
  };
  positions: Position[];
  closed: ClosedTrade[];
  decisions: Decision[];
  sources: Source[];
  costs: { today: number; total: number; byDay: CostDay[] };
  families: Family[];
}

export const S = snapshot as unknown as Snapshot;

/** Read a mandate field. The policy is open-ended JSON, so it is read through
 *  an accessor rather than asserted field by field at each call site. */
export const policyNum = (key: string, fallback = 0): number => {
  const v = S.mandate.policy[key];
  return typeof v === "number" ? v : fallback;
};

export const money = (n: number, cents = false) =>
  n.toLocaleString("en-US", {
    style: "currency", currency: "USD",
    minimumFractionDigits: cents ? 2 : 0,
    maximumFractionDigits: cents ? 2 : 0,
  });

export const signed = (n: number) =>
  (n >= 0 ? "+" : "−") + money(Math.abs(n), true);

export const pct = (n: number, dp = 1) => `${(n * 100).toFixed(dp)}%`;

export const signedPct = (n: number) =>
  (n >= 0 ? "+" : "−") + `${(Math.abs(n) * 100).toFixed(2)}%`;

export const day = (iso: string | null) =>
  iso ? new Date(iso).toLocaleDateString("en-GB",
    { day: "numeric", month: "short", year: "numeric" }) : "—";

/** Has the pilot actually done anything yet? */
export const started =
  S.counts.openPositions > 0 || S.counts.completedTrades > 0;

/** Each promise, and whether it currently holds. Stated, not assumed. */
export type Check = { rule: string; claim: string; ok: boolean; detail: string };

export function checks(): Check[] {
  const c = S.compliance;
  return [
    {
      rule: "R5", claim: "No single stock above " + pct(c.positionCapPct, 0),
      ok: c.largestPositionPct <= c.positionCapPct + 1e-9,
      detail: S.counts.openPositions
        ? `largest position is ${pct(c.largestPositionPct)} of the book`
        : "nothing held",
    },
    {
      // Not a numbered requirement: the brief asks only that no single stock
      // exceeds 10%. The sector cap is Karthik's own, which is why it is
      // labelled for the mandate rather than for the brief -- and why it is
      // shown at all, since a rule the client added is a rule the client will
      // look for.
      rule: "Cap", claim: `No single sector above ${pct(c.sectorCapPct, 0)} of the portfolio`,
      ok: c.largestSectorPct <= c.sectorCapPct + 1e-9,
      detail: S.counts.openPositions
        ? `most concentrated sector is ${pct(c.largestSectorPct)} of the book`
        : "nothing held",
    },
    {
      rule: "R4", claim: `Every position sold within ${c.maxHoldingDays} trading days`,
      ok: c.overdue.length === 0,
      detail: c.overdue.length
        ? `past deadline: ${c.overdue.join(", ")}`
        : "no position is past its deadline",
    },
    {
      rule: "R6", claim: "Never out of cash",
      ok: c.cashPct >= c.cashFloorPct,
      detail: `${pct(c.cashPct)} in cash, floor is ${pct(c.cashFloorPct, 0)}`,
    },
    {
      rule: "R7", claim: "At least 20 completed trades",
      ok: S.counts.completedTrades >= S.counts.targetTrades,
      detail: `${S.counts.completedTrades} of ${S.counts.targetTrades} so far`,
    },
    {
      rule: "R3", claim: "Every position traced to a news event",
      ok: S.positions.every((p) => !!p.url) && S.closed.every((t) => !!t.url),
      detail: "each trade below links to the story behind it",
    },
    {
      rule: "R17", claim: "Paper account only",
      ok: S.paperOnly,
      detail: "the build refuses to start against a live endpoint",
    },
  ];
}
