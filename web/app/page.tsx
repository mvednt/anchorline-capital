import { S, checks, money, signed, signedPct, started, day, policyNum } from "./data";

export default function Home() {
  const c = checks();
  const failing = c.filter((x) => !x.ok && x.rule !== "R7");

  return (
    <>
      {!started && (
        <div className="banner">
          No position has been opened yet in this window. The figures below are
          the account as it stands, not results.
        </div>
      )}
      {failing.length > 0 && (
        <div className="banner">
          {failing.length} of the pilot&apos;s own rules is not currently
          holding: {failing.map((f) => f.rule).join(", ")}. See below.
        </div>
      )}

      <div className="grid">
        <div className="card">
          <div className="label">Account</div>
          <div className="value">{money(S.account.equity)}</div>
          <div className={"note " + (S.account.pnl >= 0 ? "good" : "bad")}>
            {signed(S.account.pnl)} ({signedPct(S.account.pnlPct)}) since opening
          </div>
        </div>
        <div className="card">
          <div className="label">Open positions</div>
          <div className="value">{S.counts.openPositions}</div>
          <div className="note">
            Cap: {policyNum("max_concurrent_positions", 8)} at once,{" "}
            {Math.round(S.compliance.positionCapPct * 100)}% each
          </div>
        </div>
        <div className="card">
          <div className="label">Completed trades</div>
          <div className="value">
            {S.counts.completedTrades}
            <span className="mute" style={{ fontSize: 16 }}>
              {" "}/ {S.counts.targetTrades}
            </span>
          </div>
          <div className="bar">
            <i style={{
              width: `${Math.min(100,
                (S.counts.completedTrades / S.counts.targetTrades) * 100)}%`,
            }} />
          </div>
        </div>
        <div className="card">
          <div className="label">Cost to run</div>
          <div className="value">{money(S.costs.total, true)}</div>
          <div className="note">
            {S.counts.cycles} decision {S.counts.cycles === 1 ? "cycle" : "cycles"} so far
          </div>
        </div>
      </div>

      <h2>Does it keep its promises?</h2>
      <ul className="checks">
        {c.map((x) => (
          <li key={x.rule}>
            <span className="mute tabular" style={{ minWidth: 34 }}>{x.rule}</span>
            <span className="claim">
              {x.claim}
              <div className="detail">{x.detail}</div>
            </span>
            <span className={"pill " + (x.ok ? "ok" : "no")}>
              {x.ok ? "holding" : "not yet"}
            </span>
          </li>
        ))}
      </ul>

      <h2>How it decides</h2>
      <p className="mute" style={{ marginTop: 0 }}>
        Each evening the system reads the day&apos;s company news and filings,
        and asks one question of every story: has something happened{" "}
        <em>to</em> this company that changes what it is worth? A story where
        the company is merely mentioned — as an adviser, an index member, a
        comparison — is not a reason to buy it. What survives that test is
        sized against the mandate and, if it still fits, bought at the open with
        a target and a stop that live at the broker.
      </p>
      <p className="mute">
        Quiet days are expected. The pilot has passed over{" "}
        {S.decisions.filter((d) => !d.accepted).length} candidates so far, each
        with a recorded reason, because a trade without a good reason is worse
        than no trade.
      </p>

      <div className="stamp">
        Snapshot taken {day(S.generatedAt)} · mandate v{S.mandate.version} ·{" "}
        {S.counts.newsItems.toLocaleString()} news items ingested · paper account only
      </div>
    </>
  );
}
