// Single source of truth for "has the pilot started trading yet".
// Once the execution layer is live this reads the database; until then it is
// explicit about being pre-pilot rather than showing invented numbers.
export const PILOT = {
  started: false,
  account: "Alpaca paper",
  startingEquity: 100_000,
  windowNote: "Pilot window not yet opened",
};

export const fmt = (n: number) =>
  n.toLocaleString("en-US", { style: "currency", currency: "USD", maximumFractionDigits: 0 });
