import { PILOT, fmt } from "../status";

export default function Anand() {
  return (
    <>
      <div className="banner">Summary view. The pilot window has not opened.</div>
      <div className="grid">
        <div className="card">
          <div className="label">Account value</div>
          <div className="value">{fmt(PILOT.startingEquity)}</div>
          <div className="note">Paper · unchanged</div>
        </div>
        <div className="card">
          <div className="label">Trades completed</div>
          <div className="value">0</div><div className="note">Target 20</div>
        </div>
        <div className="card">
          <div className="label">Largest single holding</div>
          <div className="value">0%</div><div className="note">Hard cap 10%</div>
        </div>
      </div>
      <h2>The short version</h2>
      <p>
        The pilot buys a stock only when a specific piece of news says something has
        changed for that company, and sells it within three trading days. Nothing is
        concentrated: no single stock may exceed a tenth of the book, and the account
        is never allowed to run out of cash. It trades a paper account — none of the
        families&apos; money is at risk here.
      </p>
    </>
  );
}
