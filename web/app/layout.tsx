import "./globals.css";
import type { Metadata } from "next";

export const metadata: Metadata = {
  title: "Anchorline Capital — News-Driven Pilot",
  description:
    "Paper-trading pilot dashboard: every position traced to a specific news event.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>
        <div className="wrap">
          <header className="masthead">
            <h1>Anchorline Capital</h1>
            <p className="sub">
              News-driven paper-trading pilot · Alpaca paper account · no real money
            </p>
            <nav className="roles">
              <a href="/">Overview</a>
              <a href="/karthik">Investment head</a>
              <a href="/family">Family POC</a>
              <a href="/anand">Mr Anand</a>
            </nav>
          </header>
          {children}
          <footer>
            Paper trading only. This system places no live orders and is connected to
            no real money.
          </footer>
        </div>
      </body>
    </html>
  );
}
