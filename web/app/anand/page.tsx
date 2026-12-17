import { S, money, signed, signedPct, pct, day, started } from "../data";

export const metadata = { title: "Summary — Anchorline pilot" };

export default function Anand() {
  const wins = S.closed.filter((t) => t.pnl > 0).length;
  const best = [...S.closed].sort((a, b) => b.pnl - a.pnl)[0];

  return (
    <>
      <div style={{ margin: "8px 0 4px" }}>
        <div className="label">The pilot is worth</div>
        <div className="big">{money(S.account.equity, true)}</div>
        <div className={S.account.pnl >= 0 ? "good" : "bad"}>
          {signed(S.account.pnl)} ({signedPct(S.account.pnlPct)}) on{" "}
          {money(S.account.startingEquity)} of paper money
        </div>
      </div>

      <div className="grid" style={{ marginTop: 28 }}>
        <div className="card">
          <div className="label">Trades completed</div>
          <div className="value">{S.counts.completedTrades}</div>
          <div className="note">
            {S.counts.completedTrades
              ? `${wins} of them made money`
              : "none finished yet"}
          </div>
        </div>
        <div className="card">
          <div className="label">Held right now</div>
          <div className="value">{S.counts.openPositions}</div>
          <div className="note">
            {S.counts.openPositions ? "each sold within 3 days" : "all in cash"}
          </div>
        </div>
        <div className="card">
          <div className="label">Costs to run</div>
          <div className="value">{money(S.costs.total, true)}</div>
          <div className="note">in total, so far</div>
        </div>
      </div>

      <h2>In one paragraph</h2>
      <p style={{ marginTop: 0 }}>
        {started ? (
          <>
            The system has opened {S.counts.completedTrades + S.counts.openPositions}{" "}
            position{S.counts.completedTrades + S.counts.openPositions === 1 ? "" : "s"},
            each one because of a specific piece of company news it can point
            to. It has run {S.counts.cycles} decision{" "}
            {S.counts.cycles === 1 ? "cycle" : "cycles"} and passed over{" "}
            {S.decisions.filter((d) => !d.accepted).length} candidates that did
            not clear its bar.{" "}
            {best && best.pnl > 0 && (
              <>Its best trade so far was {best.symbol}, {signed(best.pnl)}.</>
            )}
          </>
        ) : (
          <>
            The system is built and has been tested end to end, but has not yet
            opened a position in this window.
          </>
        )}{" "}
        Nothing here is real money: the account is a paper account at Alpaca,
        and the build refuses to start against a live one.
      </p>

      <h2>The limits it works inside</h2>
      <div className="split">
        <div className="card">
          <div className="label">Most in one company</div>
          <div className="value">{pct(S.compliance.positionCapPct, 0)}</div>
          <div className="note">
            currently {pct(S.compliance.largestPositionPct)}
          </div>
        </div>
        <div className="card">
          <div className="label">Longest it holds anything</div>
          <div className="value">{S.compliance.maxHoldingDays} days</div>
          <div className="note">sold automatically on the deadline</div>
        </div>
      </div>

      <p className="mute" style={{ marginTop: 20 }}>
        These are deliberate. Concentration is what makes a good week look
        brilliant and a bad week unrecoverable, and this pilot is meant to show
        whether the idea works — not to win a quarter.
      </p>

      <div className="stamp">
        Snapshot taken {day(S.generatedAt)} · full detail on the investment
        head&apos;s page.
      </div>
    </>
  );
}
