import { PILOT, fmt } from "../status";

export default function Karthik() {
  return (
    <>
      <div className="banner">
        Investment head view — everything, including what a day of running this costs.
        The pilot window has not opened; no trades have been placed.
      </div>
      <div className="grid">
        <div className="card">
          <div className="label">Equity</div><div className="value">{fmt(PILOT.startingEquity)}</div>
          <div className="note">Paper account</div>
        </div>
        <div className="card">
          <div className="label">Run cost, today</div><div className="value">$0.00</div>
          <div className="note">Model calls + data, booked per call</div>
        </div>
        <div className="card">
          <div className="label">Run cost, pilot</div><div className="value">$0.00</div>
          <div className="note">Cumulative</div>
        </div>
        <div className="card">
          <div className="label">Decisions logged</div><div className="value">0</div>
          <div className="note">Including rejected ones, with reasons</div>
        </div>
      </div>

      <h2>Open positions</h2>
      <table>
        <thead><tr><th>Symbol</th><th>Why</th><th>Source</th><th>Must exit by</th><th>P&amp;L</th></tr></thead>
        <tbody><tr><td colSpan={5} style={{ color: "var(--mute)" }}>No open positions.</td></tr></tbody>
      </table>

      <h2>Why nothing traded</h2>
      <table>
        <thead><tr><th>Symbol</th><th>Rejected because</th><th>Conviction</th></tr></thead>
        <tbody><tr><td colSpan={3} style={{ color: "var(--mute)" }}>
          No decision cycles have run yet. Every rejection is recorded here with its reason,
          so a quiet day can be read rather than guessed at.
        </td></tr></tbody>
      </table>

      <h2>Source trust</h2>
      <p className="sub">
        Each publisher carries a weight that moves as its calls are settled: a source whose
        stories led to losses counts for less next time. Weights appear here once trades close.
      </p>
    </>
  );
}
