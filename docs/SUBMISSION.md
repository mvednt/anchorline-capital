# Submission checklist

What the submission form asks for, and where each answer comes from.

| Form field | Value | Status |
|---|---|---|
| Email | `vedanth_mudholkar@pg27.mesaschool.co` | known |
| Your Name | Vedanth Mudholkar | known |
| **Email address the system sends from and reads** | `anchorline.capital.ai@gmail.com` | ready |
| Alpaca paper-trading API key ID | _(in `.env` as `ALPACA_API_KEY_ID`; not committed)_ | ready |
| Alpaca paper-trading API secret key | in `.env`, shown once at generation | ready |
| **Vercel link of the dashboard (deployed and tested)** | to be deployed | pending build |
| GitHub repo link | to be created | pending build |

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
   Still needs its OAuth credentials before the email loop can run.

Everything else — schema, news ingestion, source trust, decision engine, dashboard —
can be built before either arrives.
