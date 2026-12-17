# Running the pilot unattended

R1 asks for a system that runs with no human intervention for the whole
window, and R2 explains why that is hard: the US market opens at 20:00 IST and
closes at 02:30 IST, so the entire trading day happens while everyone in
Coimbatore is asleep. Nothing here may depend on somebody being awake to start
it.

GitHub Actions is the scheduler. Vercel was the obvious alternative and cannot
do it: cron on the Hobby plan fires once a day, and this pilot needs six
distinct moments.

## The day

All times UTC, because that is what cron speaks. IST is UTC+5:30; the US market
runs 14:30-21:00 UTC in winter and 13:30-20:00 UTC in summer.

| Workflow | Cron | IST | What it does |
|---|---|---|---|
| `premarket` | `10 11 * * 1-5` | 16:40 | Ingest the news, run the decision cycle, email the daily report |
| `market-open` | `35 13`, `35 14 * * 1-5` | 19:05, 20:05 | Place the orders the cycle decided on |
| `monitor` | `5 14-21 * * 1-5` | 19:35-02:35 hourly | Reconcile with the broker, close what has hit its deadline |
| `inbox` | `*/15 * * * *` | every quarter hour | Read Karthik's mail, apply mandate changes, reply |
| `tests` | on push | — | The suite, against a real Postgres |

Three things about that table are deliberate.

**The report goes out 200 minutes before the open.** R14 wants it before the
open, and GitHub's cron is best-effort — a busy minute runs late, sometimes by
half an hour. The margin is the feature.

**`market-open` has two cron lines for one event.** The US open is 13:30 UTC in
summer and 14:30 in winter. A schedule pinned to either is wrong for half the
year, and a rule encoding the switchover is a thing that rots silently. So both
run, and Alpaca's own clock arbitrates: the executor asks whether the market is
open and sends nothing when it is not. The run that lands in the closed
half-hour costs a minute and logs `market is closed`. Running twice is safe
regardless — the executor skips any decision that already has a trade against
it.

**The report runs even when the steps before it failed.** A day the system fell
over is exactly the day Karthik most needs to hear from it, and a report built
on a failed cycle is still true: it says nothing was decided.

## The mailbox

Gmail's SMTP and IMAP do not accept the account password -- Google removed
"less secure app access" in 2022 -- so the pilot needs an app password, a
16-character token issued for one application.

1. Turn on 2-Step Verification: https://myaccount.google.com/signinoptions/twosv
   The app passwords page offers nothing until this is on, which is the usual
   reason it appears to be missing.
2. Create one: https://myaccount.google.com/apppasswords
3. Store it without it passing through a terminal or a transcript:

```bash
./scripts/set_secret.py GMAIL_APP_PASSWORD --github
```

4. Prove both directions work, without emailing anyone:

```bash
./scripts/check_mail.py
```

Google displays the password as four groups of four. The spaces are not part
of it, and pasting them is the commonest reason a correct credential is
refused; `set_secret.py` strips them.

## The database

The pilot's database is the Supabase project `anchorline-capital`
(`hiaixnuoijkvdqzdsfpl`), in `us-east-1` — near GitHub's runners and near
Alpaca, which matters far more than being near Coimbatore, since the pipeline
is the only heavy user.

**Connect through the session pooler, not the direct endpoint.**

```
postgresql://postgres.hiaixnuoijkvdqzdsfpl:PASSWORD@aws-2-us-east-1.pooler.supabase.com:5432/postgres
```

Supabase's direct endpoint (`db.<ref>.supabase.co`) is IPv6-only unless you pay
for the IPv4 add-on, and GitHub's runners are IPv4. The session pooler is IPv4
proxied for free. It has to be the *session* pooler rather than the transaction
pooler on 6543: psycopg3 promotes repeated queries to prepared statements, and
transaction-mode pooling breaks those.

Any other Postgres 16 or later will do; the schema is vanilla.

`.env` points at that database, so local runs and the scheduled runs see the
same state -- which is right, since the pilot has one database and one set of
books. It does mean the tests would write to it, so the database-backed tests
take `TEST_DATABASE_URL` and prefer it:

```sh
TEST_DATABASE_URL="$(./scripts/devdb.sh dsn)" pytest
```

That is worth the habit for a second reason: against us-east-1 the suite takes
about 30 seconds, against the local socket about a fifth of one. CI sets
`DATABASE_URL` to its own disposable Postgres and is unaffected either way.

Note that `devdb.sh` serves over a Unix socket rather than TCP, so
`postgresql://localhost:54410/...` will be refused -- take the DSN from
`./scripts/devdb.sh dsn` rather than writing one out. The one hard
requirement is that GitHub's runners can reach it, so a database bound to
localhost cannot serve the scheduled pilot however well it serves development.

```bash
DATABASE_URL='postgresql://...' ./scripts/bootstrap_db.py
```

That applies each migration once and records it in a `schema_migrations`
ledger, so re-running is a no-op and "has 003 been applied to this database?"
has an answer. Each migration runs in its own transaction: one that fails is
rolled back and not recorded, and the ones before it stay applied. `--dry-run`
says what would happen; `--adopt` records the migrations as applied without
running them, which is right only for a database whose schema already exists
and predates the ledger.

A free-tier database that pauses when idle is worth a thought. Supabase pauses
after about a week, which is roughly the length of this pilot -- but the inbox
workflow runs every fifteen minutes, so in practice the database never goes
idle long enough. The dashboard does not depend on it either way, since the
site is built from a committed snapshot rather than a live query.

## Configuration

Settings → Secrets and variables → Actions.

Rather than filling thirteen boxes by hand, fill `.env` and copy it up:

```bash
./scripts/sync_secrets.py --dry-run     # names and lengths, no values
./scripts/sync_secrets.py
```

Values are piped to `gh`, never passed as arguments, so they stay out of the
process list; nothing is printed but names and lengths. It refuses to sync a
`DATABASE_URL` that points at localhost -- the one value that looks right and
cannot work, since the runners have no route to it.

Then confirm the whole thing is ready:

```bash
./scripts/preflight.py --github
```

That checks the paper-only guard, the broker, the database and whether its
migrations are applied, the mailbox in both directions, the model keys and
their fallback, and the Actions secrets. It places no orders, sends no mail
and spends nothing. Non-zero exit means the pilot cannot yet run unattended,
and each line says what to do.

### Secrets

| Name | Needed for | Without it |
|---|---|---|
| `ALPACA_API_KEY_ID` | everything | every job fails at the credential check |
| `ALPACA_API_SECRET_KEY` | everything | as above |
| `DATABASE_URL` | everything | as above |
| `OPENROUTER_API_KEY` | the decision cycle | falls back to Gemini |
| `GEMINI_API_KEY` | the fallback | no decisions if OpenRouter is also down |
| `GMAIL_ADDRESS` | mail, both ways | no daily report, no inbound instructions |
| `GMAIL_APP_PASSWORD` | mail, both ways | as above |
| `SEC_USER_AGENT` | EDGAR filings | EDGAR refuses the requests; other feeds still work |

There is deliberately no deployment credential in that list. Publishing the
dashboard used to need a Vercel token, an org id and a project id; it now needs
nothing, because Vercel builds the site from this repository itself. That is
one fewer secret to hold, rotate and leak, and one fewer way for the pilot to
be "working" while the published link quietly rots.

The first three are checked explicitly at the start of every run, so a missing
one fails in ten seconds with a readable message rather than three steps later
with a stack trace.

### Variables

| Name | Value | Meaning |
|---|---|---|
| `EXECUTION_ENABLED` | `true` | place orders. Anything else, including unset, means every trading job runs as a dry run and says so |
| `COUNTERPARTY_EMAIL` | `squad_1@pg27.mesaschool.co` | where reports go and whose instructions are obeyed |

`EXECUTION_ENABLED` is a variable rather than a secret on purpose. It is a
switch, not a credential, and anyone auditing the pilot should be able to read
it. Unset means dry, so a half-configured repository cannot place orders.

## Where sector data comes from

The mandate caps any one sector at 30% and can ban sectors outright, and both
are things Karthik may change by email. Until recently neither was enforced:
nothing in the pilot knew what business a company was in, and the gate said so
every cycle rather than pretending otherwise.

It now asks the SEC. Every filer carries a Standard Industrial Classification
code, the pilot is already an EDGAR client with an accepted User-Agent, and so
the classification costs one request per symbol, once, with no new vendor, key
or dependency. `anchorline/data/sectors.py` folds the four-digit codes into the
eleven sectors people reason about; `anchorline/data/classify.py` caches the
answers in `symbol_sectors`.

Three things about it are worth knowing before you debug it.

**SIC is coarse and old.** Palo Alto Networks files as "Computer Peripheral
Equipment". The mapping does not need to be right so much as stable and
honest: a cap exists to stop the book quietly becoming one bet, and SIC groups
correlated businesses closely enough for that. Where it is wrong it is wrong in
public, in a table with the reasoning next to it.

**Unknown is a real answer.** ADRs, ETFs and new shells often have no SEC
classification. Those count towards an `unclassified` bucket which is capped
like any other sector, so an unclassifiable symbol is conservative rather than
unlimited, and the daily report names them.

**A lookup failure is not cached, a "no such filer" is.** Otherwise one bad
night would be remembered as a fact about a company, or the pilot would ask
the SEC about the same untradeable ETF on every cycle forever. The absence of
a row means "not asked yet"; a row with `unresolved` means "asked, no answer".

The gate itself stays pure — no network, no database, no model. Sectors are
resolved by the caller and passed in. Pass none and the sector rules simply do
not apply, which is what stops an SEC outage from becoming a trading outage.
Both the decision cycle and the executor resolve independently, because the
mandate can change in the hours between them and only a check at execution
time can stop an order the new mandate forbids.

## How the dashboard stays current

The site is built from `web/data/snapshot.json`, a committed file, not from a
live query. R16 is blunt — a link that does not open scores zero — and a
dashboard that queries a database at request time has a dependency that can be
asleep, rate limited, or rotated out of credentials on the morning somebody
opens the link. A free-tier Postgres pauses after about a week of inactivity,
which is roughly the length of this pilot.

So each run exports the snapshot and commits it if the data moved. That commit
is the deploy: the Vercel project is linked to this repository, watches `main`,
and builds whenever something lands. Nothing in the workflow calls Vercel.

Two consequences worth stating plainly.

The commit must **not** carry `[skip ci]`. Vercel honours that marker as well
as GitHub does, so adding it would freeze the published site on whichever
snapshot was current at the time while every run went on reporting success —
the worst kind of failure, because it is invisible. Nothing re-runs without it:
GitHub does not start a workflow from a push made with `GITHUB_TOKEN`.

And the push is now load-bearing. It is retried three times, rebasing on
whatever landed first, and then gives up with a warning rather than failing the
run. Under the old token-based deploy a lost push still left the live site
correct, because the deploy uploaded the working tree; it no longer does. A
run that warns `could not push the snapshot` has left the dashboard one cycle
behind, and the next successful run will carry it forward.

Only the data moving triggers a build — `scripts/snapshot_changed.py` ignores
the `generatedAt` timestamp — so the free plan's daily deployment allowance is
spent on real changes rather than on the clock.

The inbox is the exception. It runs ninety-six times a day and almost always
has nothing new to show, so it publishes only on runs where it actually changed
the mandate. The hourly monitor refreshes the figures regardless.

## Running twice

Scheduled systems get run twice: cron occasionally double-fires, and re-running
a failed step is the first thing anyone tries. Each job is guarded, and the
guards are not the same shape because the risks are not:

- **Decide** takes a lock on `decide:<date>` in `job_runs`. Without it a second
  cycle writes a *second* accepted decision for the same symbol, and since both
  are unexecuted the executor buys both — two legal 8% positions becoming one
  16% one, R5 breached by the system agreeing with itself twice.
- **Execute** needs no lock. It selects decisions that have no trade against
  them, which is exact, and lets the two market-open runs be a feature.
- **Report** claims its row in `emails_out` before sending, so a second run
  finds the slot taken.
- **Monitor** is reconciliation; running it again converges on the same state.

A *failed* run does not keep its lock (migration 003). The window runs while
nobody is awake, so an automatic retry is the only recovery available, and a
guard that blocked the retry along with the double-fire would cost more days
than it saved. The failed row stays as the record of what happened.

## Running a job by hand

Every workflow has `workflow_dispatch`, so Actions → the workflow → Run
workflow does what the cron would have done. That is also how to rehearse the
whole day without waiting for one.
