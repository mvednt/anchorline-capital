import { S, money, signed, signedPct, pct, day } from "../data";
import type { Decision } from "../data";

export const metadata = { title: "Investment head — Anchorline pilot" };

export default function Karthik() {
  const byDay = new Map<string, Decision[]>();
  for (const d of S.decisions) {
    if (!d.date) continue;
    if (!byDay.has(d.date)) byDay.set(d.date, []);
    byDay.get(d.date)!.push(d);
  }
  const days = [...byDay.keys()].sort().reverse();
  const learned = S.sources.filter((s) => s.attributed > 0);
  const perCycle = S.counts.cycles ? S.costs.total / S.counts.cycles : 0;

  return (
    <>
      <div className="grid">
        <div className="card">
          <div className="label">Equity</div>
          <div className="value">{money(S.account.equity, true)}</div>
          <div className={"note " + (S.account.pnl >= 0 ? "good" : "bad")}>
            {signed(S.account.pnl)} ({signedPct(S.account.pnlPct)})
          </div>
        </div>
        <div className="card">
          <div className="label">Cash</div>
          <div className="value">{money(S.account.cash)}</div>
          <div className="note">
            {pct(S.compliance.cashPct)} of equity · floor{" "}
            {pct(S.compliance.cashFloorPct, 0)}
          </div>
        </div>
        <div className="card">
          <div className="label">Realised</div>
          <div className={"value " + (S.account.realised >= 0 ? "good" : "bad")}>
            {signed(S.account.realised)}
          </div>
          <div className="note">across {S.counts.completedTrades} closed trade(s)</div>
        </div>
        <div className="card">
          <div className="label">Cost per cycle</div>
          <div className="value">{money(perCycle, true)}</div>
          <div className="note">
            {money(S.costs.today, true)} today · {money(S.costs.total, true)} to date
          </div>
        </div>
      </div>

      {S.compliance.tradingPaused && (
        <div className="banner" style={{ marginTop: 24 }}>
          Trading is paused under mandate v{S.mandate.version}. No new positions
          will be opened until that changes.
        </div>
      )}

      <h2>What it costs to run</h2>
      <table>
        <thead>
          <tr><th>Day</th><th>Spend</th><th>Input tokens</th><th>Output tokens</th></tr>
        </thead>
        <tbody>
          {S.costs.byDay.length === 0 && (
            <tr><td colSpan={4} className="mute">Nothing spent yet.</td></tr>
          )}
          {S.costs.byDay.map((c) => (
            <tr key={c.day}>
              <td>{day(c.day)}</td>
              <td className="tabular">{money(c.amount, true)}</td>
              <td className="tabular mute">{c.inputTokens.toLocaleString()}</td>
              <td className="tabular mute">{c.outputTokens.toLocaleString()}</td>
            </tr>
          ))}
        </tbody>
      </table>

      <h2>Where the risk is concentrated</h2>
      <p className="mute" style={{ marginTop: 0 }}>
        The 10% per-stock cap does not stop three positions in the same
        industry, which is one bet wearing three names. The mandate caps any
        one sector at {pct(S.compliance.sectorCapPct, 0)}; sectors come from
        each company&apos;s SEC industry classification.
      </p>

      {S.compliance.bannedSectors.length > 0 && (
        <div className="banner" style={{ marginBottom: 16 }}>
          Banned under mandate v{S.mandate.version}:{" "}
          {S.compliance.bannedSectors.join(", ")}. No position will be opened
          in {S.compliance.bannedSectors.length === 1 ? "it" : "them"}.
        </div>
      )}

      {S.compliance.sectorExposure.length === 0 ? (
        <div className="quiet">
          <strong>Nothing is held, so nothing is concentrated.</strong>
          The cap binds when the book has positions in it. What the pilot is
          finding is shown below.
        </div>
      ) : (
        <table>
          <thead>
            <tr>
              <th>Sector</th><th>Held</th>
              <th>Share of book</th><th style={{ width: "38%" }}>Against the cap</th>
            </tr>
          </thead>
          <tbody>
            {S.compliance.sectorExposure.map((x) => {
              const ofCap = S.compliance.sectorCapPct
                ? x.pct / S.compliance.sectorCapPct
                : 0;
              return (
                <tr key={x.sector}>
                  <td className="sym" style={{ textTransform: "capitalize" }}>
                    {x.sector}
                  </td>
                  <td className="tabular">{money(x.value)}</td>
                  <td className="tabular">{pct(x.pct)}</td>
                  <td>
                    <div className="bar">
                      <i style={{ width: `${Math.min(100, ofCap * 100)}%` }} />
                    </div>
                    <div className="why">
                      {pct(Math.min(1, ofCap), 0)} of the{" "}
                      {pct(S.compliance.sectorCapPct, 0)} allowance
                    </div>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}

      {S.compliance.consideredMix.length > 0 && (
        <>
          <h3 style={{ fontSize: 14, margin: "26px 0 6px" }}>
            What the last cycle was looking at
          </h3>
          <p className="mute" style={{ margin: "0 0 12px", fontSize: 13 }}>
            Candidates assessed on {day(S.compliance.consideredCycle)}, by
            sector. This is not exposure — none of these need have been bought.
            It is the early warning: when most of what clears the relevance
            floor sits in one industry, that is the day the cap starts to
            matter.
          </p>
          <table>
            <tbody>
              {S.compliance.consideredMix.map((x) => {
                const total = S.compliance.consideredMix
                  .reduce((n, y) => n + y.count, 0);
                return (
                  <tr key={x.sector}>
                    <td style={{ textTransform: "capitalize" }}>{x.sector}</td>
                    <td className="tabular mute" style={{ width: 90 }}>
                      {x.count} of {total}
                    </td>
                    <td style={{ width: "50%" }}>
                      <div className="bar">
                        <i style={{ width: `${(x.count / total) * 100}%` }} />
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </>
      )}

      <h2>Positions held</h2>
      {S.positions.length === 0 ? (
        <div className="quiet">
          <strong>Nothing is held right now.</strong>
          Every position the pilot has opened has been closed — by its target,
          its stop, or the three-day deadline.
        </div>
      ) : (
        <table>
          <thead>
            <tr>
              <th>Symbol</th><th>Entry</th><th>Size</th>
              <th>Target / stop</th><th>Exit by</th><th>Why</th>
            </tr>
          </thead>
          <tbody>
            {S.positions.map((p) => (
              <tr key={p.symbol}>
                <td className="sym">
                  {p.symbol}
                  <div className="why" style={{ textTransform: "capitalize" }}>
                    {p.sector}
                  </div>
                </td>
                <td className="tabular">{p.qty} @ {money(p.entryPrice, true)}</td>
                <td className="tabular">
                  {money(p.entryValue)}
                  <div className="why">{pct(p.pctOfPortfolio)} of book</div>
                </td>
                <td className="tabular mute">
                  {money(p.takeProfit, true)} / {money(p.stopLoss, true)}
                </td>
                <td>{day(p.mustExitBy)}</td>
                <td>
                  <a href={p.url ?? undefined} target="_blank" rel="noopener noreferrer">
                    {p.headline?.slice(0, 64)}
                  </a>
                  <div className="why">{p.source} · conviction {p.conviction.toFixed(2)}</div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <h2>Closed trades</h2>
      {S.closed.length === 0 ? (
        <div className="quiet">
          <strong>No trade has been completed yet.</strong>
          R7 asks for twenty by the end of the pilot.
        </div>
      ) : (
        <table>
          <thead>
            <tr>
              <th>Symbol</th><th>In → out</th><th>Result</th>
              <th>Closed by</th><th>Source</th>
            </tr>
          </thead>
          <tbody>
            {S.closed.map((t, i) => (
              <tr key={i}>
                <td className="sym">{t.symbol}</td>
                <td className="tabular">
                  {money(t.entryPrice, true)} → {money(t.exitPrice, true)}
                  <div className="why">{t.qty} shares · {day(t.exitAt)}</div>
                </td>
                <td className={"tabular " + (t.pnl >= 0 ? "good" : "bad")}>
                  {signed(t.pnl)}
                  <div className="why">{signedPct(t.pnlPct)}</div>
                </td>
                <td className="mute">{t.reason?.replace(/_/g, " ")}</td>
                <td>
                  <a href={t.url ?? undefined} target="_blank" rel="noopener noreferrer">{t.source}</a>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <h2>Every decision, and the reason for it</h2>
      <p className="mute" style={{ marginTop: 0 }}>
        Including the ones that led nowhere. A quiet day is a day with reasons,
        not a day with nothing in it.
      </p>
      {days.length === 0 && (
        <div className="quiet">
          <strong>No decision cycle has run yet.</strong>
        </div>
      )}
      {days.map((d) => {
        const items = byDay.get(d)!;
        const bought = items.filter((x) => x.accepted);
        return (
          <div key={d} style={{ marginBottom: 28 }}>
            <h3 style={{ fontSize: 14, margin: "18px 0 8px" }}>
              {day(d)}{" "}
              <span className="pill">
                {bought.length ? `${bought.length} bought` : "quiet day"}
              </span>
            </h3>
            <table>
              <tbody>
                {items.map((x, i) => (
                  <tr key={i}>
                    <td style={{ width: 70 }} className="sym">{x.symbol}</td>
                    <td style={{ width: 56 }} className="tabular mute">
                      {x.conviction.toFixed(2)}
                    </td>
                    <td style={{ width: 76 }}>
                      <span className={"pill " + (x.accepted ? "ok" : "")}>
                        {x.accepted ? "bought" : "passed"}
                      </span>
                    </td>
                    <td>
                      <a href={x.url ?? undefined} target="_blank" rel="noopener noreferrer">
                        {x.headline?.slice(0, 80)}
                      </a>
                      <div className="why">
                        {x.accepted
                          ? `${x.source}`
                          : `${x.source} · ${x.rejection ?? "no reason recorded"}`}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        );
      })}

      <h2>What it has learned about its sources</h2>
      <p className="mute" style={{ marginTop: 0 }}>
        Every source starts on its tier&apos;s base weight. When a trade closes,
        the source that carried the story moves — up if it made money, down if
        it lost. {learned.length === 0
          ? "No trade has settled yet, so every source still sits at its starting weight."
          : `${learned.length} source(s) have moved so far.`}
      </p>
      {learned.length > 0 && (
        <table>
          <thead>
            <tr>
              <th>Source</th><th>Tier</th><th>Base</th>
              <th>Learned</th><th>Effective</th><th>Record</th>
            </tr>
          </thead>
          <tbody>
            {learned.map((s) => (
              <tr key={s.name}>
                <td>{s.name}</td>
                <td className="mute">{s.tier}</td>
                <td className="tabular mute">{s.baseWeight.toFixed(2)}</td>
                <td className={"tabular " + (s.learned >= 1 ? "good" : "bad")}>
                  ×{s.learned.toFixed(3)}
                </td>
                <td className="tabular">{s.effective.toFixed(3)}</td>
                <td className="mute">{s.won}/{s.attributed} made money</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <h2>Mandate history</h2>
      <table>
        <thead>
          <tr><th>Version</th><th>Origin</th><th>What changed</th><th>When</th></tr>
        </thead>
        <tbody>
          {S.mandate.history.map((h) => (
            <tr key={h.version}>
              <td className="sym">v{h.version}</td>
              <td><span className="pill">{h.origin}</span></td>
              <td>
                {Object.keys(h.changed ?? {}).length === 0
                  ? <span className="mute">opening conditions</span>
                  : Object.entries(h.changed)
                      .map(([k, v]) => (
                        <div key={k}>
                          {k}: <span className="mute">{String(v.from)}</span> →{" "}
                          {String(v.to)}
                        </div>
                      ))}
                <div className="why">{h.rationale?.slice(0, 120)}</div>
              </td>
              <td className="mute">{day(h.at)}</td>
            </tr>
          ))}
        </tbody>
      </table>

      <h2>Rules in force (mandate v{S.mandate.version})</h2>
      <table>
        <tbody>
          {Object.entries(S.mandate.policy).map(([k, v]) => (
            <tr key={k}>
              <td className="mute">{k.replace(/_/g, " ")}</td>
              <td className="tabular">
                {Array.isArray(v)
                  ? (v.length ? v.join(", ") : "—")
                  : typeof v === "boolean" ? (v ? "yes" : "no") : String(v)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>

      <div className="stamp">Snapshot taken {day(S.generatedAt)}.</div>
    </>
  );
}
