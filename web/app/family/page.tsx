"use client";

import { useState } from "react";
import { S, money, signed, signedPct, pct, day } from "../data";

export default function Family() {
  const [slug, setSlug] = useState(S.families[0]?.slug ?? "");
  const fam = S.families.find((f) => f.slug === slug) ?? S.families[0];

  if (!fam) {
    return <div className="quiet"><strong>No families are on file yet.</strong></div>;
  }

  const share = fam.sharePct;
  const value = S.account.equity * share;
  const contributed = S.account.startingEquity * share;
  const gain = value - contributed;

  return (
    <>
      <p className="mute" style={{ marginTop: 0 }}>
        Each family sees its own share of the pooled account and nothing else —
        not other families&apos; holdings, and not their contact details.
      </p>

      <label className="label" style={{ display: "block", marginBottom: 8 }}>
        Viewing as
      </label>
      <select
        className="sel"
        value={slug}
        onChange={(e) => setSlug(e.target.value)}
      >
        {S.families.map((f) => (
          <option key={f.slug} value={f.slug}>{f.name}</option>
        ))}
      </select>

      <div style={{ margin: "28px 0 8px" }}>
        <div className="label">Your share of the pool</div>
        <div className="big">{money(value, true)}</div>
        <div className={gain >= 0 ? "good" : "bad"}>
          {signed(gain)} ({signedPct(S.account.pnlPct)}) since the pilot opened
        </div>
      </div>

      <div className="split" style={{ marginTop: 24 }}>
        <div className="card">
          <div className="label">Your stake</div>
          <div className="value">{pct(share, 2)}</div>
          <div className="note">of a {money(S.account.equity)} pool</div>
        </div>
        <div className="card">
          <div className="label">You put in</div>
          <div className="value">{money(contributed)}</div>
          <div className="note">at the start of the pilot</div>
        </div>
      </div>

      <h2>What your money is in right now</h2>
      {S.positions.length === 0 ? (
        <div className="quiet">
          <strong>Nothing, at this moment.</strong>
          The pilot holds positions for at most{" "}
          {S.compliance.maxHoldingDays} trading days and sells them again, so
          between trades the whole pool sits in cash. That is normal and not a
          sign anything is wrong.
        </div>
      ) : (
        <table>
          <thead>
            <tr><th>Company</th><th>Your part of it</th><th>Sold by</th><th>Why it was bought</th></tr>
          </thead>
          <tbody>
            {S.positions.map((p) => (
              <tr key={p.symbol}>
                <td className="sym">{p.symbol}</td>
                <td className="tabular">{money(p.entryValue * share, true)}</td>
                <td>{day(p.mustExitBy)}</td>
                <td>
                  <a href={p.url ?? undefined} target="_blank" rel="noopener noreferrer">
                    {p.headline?.slice(0, 60)}
                  </a>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <h2>Your share of completed trades</h2>
      {S.closed.length === 0 ? (
        <div className="quiet"><strong>No trade has finished yet.</strong></div>
      ) : (
        <table>
          <thead>
            <tr><th>Company</th><th>Your result</th><th>Closed by</th><th>When</th></tr>
          </thead>
          <tbody>
            {S.closed.map((t, i) => (
              <tr key={i}>
                <td className="sym">{t.symbol}</td>
                <td className={"tabular " + (t.pnl >= 0 ? "good" : "bad")}>
                  {signed(t.pnl * share)}
                  <div className="why">{signedPct(t.pnlPct)} on the position</div>
                </td>
                <td className="mute">{t.reason?.replace(/_/g, " ")}</td>
                <td className="mute">{day(t.exitAt)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <h2>How your money is protected</h2>
      <ul className="checks">
        <li>
          <span className="claim">
            No more than {pct(S.compliance.positionCapPct, 0)} of the pool in
            any one company
            <div className="detail">
              so no single bad story can take a large bite
            </div>
          </span>
        </li>
        <li>
          <span className="claim">
            Nothing held longer than {S.compliance.maxHoldingDays} trading days
            <div className="detail">positions are sold automatically on the deadline</div>
          </span>
        </li>
        <li>
          <span className="claim">
            Every position has a stop that sits at the broker
            <div className="detail">
              it works overnight, when the Indian market is closed and nobody is watching
            </div>
          </span>
        </li>
        <li>
          <span className="claim">
            Paper money only
            <div className="detail">
              this pilot is a test. No real money is invested in it.
            </div>
          </span>
        </li>
      </ul>

      <div className="stamp">Snapshot taken {day(S.generatedAt)}.</div>
    </>
  );
}
