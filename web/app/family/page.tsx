import { PILOT, fmt } from "../status";

const SHARE = 1 / 14; // placeholder: one of fourteen families, until sign-in is wired

export default function Family() {
  return (
    <>
      <div className="banner">
        Family view — your household&apos;s share only. The pilot window has not opened.
      </div>
      <div className="grid">
        <div className="card">
          <div className="label">Your share</div>
          <div className="value">{fmt(PILOT.startingEquity * SHARE)}</div>
          <div className="note">Of a {fmt(PILOT.startingEquity)} paper account</div>
        </div>
        <div className="card">
          <div className="label">Change, pilot to date</div>
          <div className="value">—</div><div className="note">No trades yet</div>
        </div>
        <div className="card">
          <div className="label">Positions held for you</div>
          <div className="value">0</div><div className="note">Never more than 10% in one stock</div>
        </div>
      </div>
      <h2>What was bought on your behalf, and why</h2>
      <table>
        <thead><tr><th>Symbol</th><th>The news behind it</th><th>Held until</th><th>Your share</th></tr></thead>
        <tbody><tr><td colSpan={4} style={{ color: "var(--mute)" }}>Nothing yet.</td></tr></tbody>
      </table>
      <p className="sub" style={{ marginTop: 20 }}>
        This is a paper account. No family money is invested in this pilot.
      </p>
    </>
  );
}
