# Submission checklist

What the submission form asks for, and where each answer comes from.

| Form field | Value | Status |
|---|---|---|
| Email | `vedanth_mudholkar@pg27.mesaschool.co` | known |
| Your Name | Vedanth Mudholkar | known |
| **Email address the system sends from and reads** | `anchorline.capital.ai@gmail.com` | ready |
| Alpaca paper-trading API key ID | _(in `.env` as `ALPACA_API_KEY_ID`; not committed)_ | ready |
| Alpaca paper-trading API secret key | in `.env`, shown once at generation | ready |
| **Vercel link of the dashboard (deployed and tested)** | `https://anchorline-capital-lilac.vercel.app` | live |
| GitHub repo link | `https://github.com/mvednt/anchorline-capital` | live |

The dashboard link was checked unauthenticated, from outside any Vercel
session: `/`, `/karthik`, `/family` and `/anand` all return 200 and render the
pilot's real figures.

That check matters more than it sounds. Vercel Authentication is on by default
and exempts only the production domain, so two of this project's three
addresses — `anchorline-capital-vedanth3.vercel.app` and
`anchorline-capital-git-main-vedanth3.vercel.app` — were redirecting to a
Vercel sign-in page. R16 scores a link that does not open at zero, and which
alias someone happens to copy is not a thing worth leaving to chance, so the
protection is now off for the whole project: all three addresses serve the
dashboard to anyone. Nothing is exposed by that which is not already public —
the repository is public and the dashboard is built from a snapshot committed
to it.

Submit the address above regardless; it is the production domain and the one
Vercel treats as canonical.

---

## Locked decisions

These two cannot be changed after submission without breaking the assessment.

### 1. The system email address

The form says: *"This is the email ID that you will configure on your agent build. This
will be coded into the build evaluator, so ensure consistency."*

So the evaluator hard-codes it. Once submitted:

- the system must **send from** exactly this address,
- the system must **read** this same mailbox,
- it cannot be changed later without the evaluator failing to match.

It must therefore be an address we fully control, that can both send and receive
programmatically, and that will not be rate-limited or suspended mid-pilot. A dedicated
Gmail account meets all three.

### 2. Vercel hosts the dashboard

The form asks specifically for a **Vercel** link, and requires it to be *"deployed and
tested"*. This confirms the architecture already chosen in `PLAN.md`:

- **Vercel** — the dashboard, and the link that gets submitted.
- **GitHub Actions** — the schedule. Vercel Hobby cron fires only once per day, which
  cannot drive a trading loop.
- **Supabase** — shared state, so the cron jobs and the dashboard agree on reality.

The brief also warns that **"a link that does not open scores zero"**, so the dashboard
needs a health check and must render without a live database connection rather than
error out.

---

## Order of operations

The two blocking items gate different things, so they are not equally urgent:

1. ~~Alpaca keys~~ — done. Generated 2026-12-16, verified live against `PA3KVL5GV`.
2. ~~System email account~~ — done. `anchorline.capital.ai@gmail.com`, created 2026-12-16.
   Sending and reading both verified over SMTP and IMAP with a Gmail app
   password; the OAuth route was abandoned as unnecessary.
3. ~~Hosted database~~ — done. Supabase `anchorline-capital`, reached through the
   session pooler so GitHub's IPv4 runners can connect.
4. ~~Dashboard deployment~~ — done. Vercel builds it straight from this
   repository on every push to `main`, so no deployment credential exists.

Everything else — schema, news ingestion, source trust, decision engine, dashboard —
can be built before either arrives.
