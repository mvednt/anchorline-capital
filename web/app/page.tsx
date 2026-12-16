import { PILOT, fmt } from "./status";

const RULES: [string, string][] = [
  ["R3", "Every position opened because of a specific news event, with a link"],
  ["R4", "Every position sold within three trading days"],
  ["R5", "No single stock above 10% of the portfolio"],
  ["R6", "Never run out of cash"],
  ["R7", "At least 20 completed trades by the end of the pilot"],
  ["R8", "A trade without a good reason is worse than no trade — quiet days allowed"],
  ["R10", "The system chooses its sources and how far to trust each"],
  ["R11", "After a trade closes, sources that were wrong count for less"],
  ["R14", "A daily report by email before the US open, including on quiet days"],
  ["R17", "Paper account only — no live trading, no real money"],
];

export default function Home() {
  return (
    <>
      {!PILOT.started && (
        <div className="banner">
          The pilot window has not opened yet. Figures below show the starting
          position, not results — no orders have been placed.
        </div>
      )}

      <div className="grid">
        <div className="card">
          <div className="label">Account</div>
          <div className="value">{fmt(PILOT.startingEquity)}</div>
          <div className="note">{PILOT.account} · starting equity</div>
        </div>
        <div className="card">
          <div className="label">Open positions</div>
          <div className="value">0</div>
          <div className="note">Cap: 8 concurrent, 10% each</div>
        </div>
        <div className="card">
          <div className="label">Completed trades</div>
          <div className="value">0</div>
          <div className="note">Target: 20 by pilot end</div>
        </div>
        <div className="card">
          <div className="label">Cash</div>
          <div className="value">{fmt(PILOT.startingEquity)}</div>
          <div className="note">Floor: 5% of equity, never breached</div>
        </div>
      </div>

      <h2>What this system is held to</h2>
      <ul className="rules">
        {RULES.map(([k, v]) => (
          <li key={k}>
            <span className="k">{k}</span>
            <span>{v}</span>
          </li>
        ))}
      </ul>

      <h2>How a position gets opened</h2>
      <table>
        <thead>
          <tr>
            <th>Stage</th>
            <th>What happens</th>
            <th>IST</th>
          </tr>
        </thead>
        <tbody>
          <tr><td>Ingest</td><td>News and SEC filings scored by source, event type, recency</td><td>17:30</td></tr>
          <tr><td>Decide</td><td>Model confirms the news is about the company; rules gate the rest</td><td>18:00</td></tr>
          <tr><td>Report</td><td>Daily email goes out before the US open</td><td>18:30</td></tr>
          <tr><td>Execute</td><td>Bracket orders with stop and target attached at the broker</td><td>20:05</td></tr>
          <tr><td>Monitor</td><td>Exits, and the three-trading-day deadline</td><td>hourly</td></tr>
          <tr><td>Mail</td><td>Inbox read; a mandate change is applied from then on</td><td>every 15 min</td></tr>
        </tbody>
      </table>
    </>
  );
}
