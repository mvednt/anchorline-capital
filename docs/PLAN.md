# Anchorline Capital — News-Driven Autonomous Trading Pilot

**Build plan.** Written after reading the brief, inspecting the live Alpaca paper account
(`PA3KVL5GV`, $100,000 cash) and the Alpaca API docs.

---

## 1. What the brief actually demands

Decoded into testable requirements. Every one of these is assessed by what the system *does*
during the window, not by what the repo claims.

| # | Requirement | Where it is enforced |
|---|---|---|
| R1 | Runs with **zero human intervention** for the whole window | Scheduler, no manual steps |
| R2 | Market opens ~8:00pm IST, closes ~2:30am IST — nobody awake | Cron in UTC, India-time reporting |
| R3 | Every position opened **because of a specific news event** | `trades.news_id` is NOT NULL, FK to `news_items` |
| R4 | Every position **sold within 3 trading days** | Forced-exit sweep using Alpaca trading calendar |
| R5 | **No single stock > 10%** of portfolio | Pre-trade sizing check + post-trade assertion |
| R6 | **Never run out of cash** | Cash floor, no margin (ignore the 2× buying power) |
| R7 | **≥ 20 completed trades** by end of pilot | Trade-pacing governor |
| R8 | "A trade without a good reason is worse than no trade" | Conviction threshold; quiet days allowed |
| R9 | **Written, checkable reason** per trade, including the news | `trades.rationale` + `news_url` |
| R10 | System **chooses** its sources and **how far to trust** each | Source registry with tier + learned weight |
| R11 | After a trade closes, **learn** — bad sources count for less | Post-close attribution updates source weight |
| R12 | Karthik **emails a change to the conditions**; follow from then on | Inbound mail → policy directive → versioned mandate |
| R13 | Other emails may arrive too | Classifier: directive / question / noise |
| R14 | **Daily email report** before US open, incl. quiet days | Pre-open job, always sends |
| R15 | Dashboard, **three roles** | Karthik (all + daily run cost), Family POC, Mr Anand |
| R16 | Live link + GitHub repo; **a link that does not open scores zero** | Uptime + health check |
| R17 | **Paper only.** No live account, no real money | Hard-coded paper endpoint, refuses live |

### The tension to design around
Mr Anand wants concentration ("everything into whatever looks hottest"). Karthik and the
committee want explainability and no blow-up. **The brief's rules are Karthik's**, so the system
obeys R5/R6/R9 and treats Mr Anand's view as a preference it can serve only *within* the rules —
it is allowed to lean into its highest-conviction idea, up to 10%.

---

## 2. Architecture

```
                       ┌──────────────────────────────────────────┐
  GitHub Actions cron  │            THE BRAIN (Python)            │
  (free, public repo)  │                                          │
        │              │  1. ingest    news + filings → score     │
        ├─ 17:30 IST ──▶  2. decide    LLM + rules → proposals    │
        ├─ 20:05 IST ──▶  3. execute   Alpaca bracket orders      │
        ├─ hourly ─────▶  4. monitor   exits, 3-day rule          │
        ├─ /15 min ────▶  5. mail      read inbox, apply policy   │
        └─ 18:30 IST ──▶  6. report    daily email to Karthik     │
                       └───────────────┬──────────────────────────┘
                                       │
                            ┌──────────▼──────────┐
                            │  Supabase Postgres  │  single source of truth
                            └──────────┬──────────┘
                                       │
                            ┌──────────▼──────────┐
                            │  Next.js on Vercel  │  3 role-scoped dashboards
                            │   (the live link)   │
                            └─────────────────────┘
```

**Why this split.** Vercel Hobby cron only fires **once per day**, which cannot drive a trading
loop — so scheduling lives in GitHub Actions (free and unlimited on public repos, 5-minute
granularity). Vercel does what it is good at: an always-available public URL for the dashboard.
Supabase holds state so the stateless cron jobs and the dashboard agree on reality.

**Belt and braces.** GitHub Actions cron can run several minutes late under load. Every
time-critical job is scheduled early and self-schedules the precise moment internally; every job
is idempotent and keyed on `(date, job_name)` so a double-fire is harmless.

---

## 3. Where credible insight comes from

The brief says the system "chooses which public news and filings to follow, and how far to trust
each source". That is a deliberate design decision, so here it is, explicitly.

### Tier A — primary, near-unfalsifiable (base weight 1.00)
| Source | Access | Why it is Tier A |
|---|---|---|
| **SEC EDGAR** 8-K, 10-Q, 10-K, Form 4, 13D/G | `data.sec.gov`, free, no key, <1s dissemination, 10 req/s cap, needs a descriptive `User-Agent` | The company telling the regulator, under penalty of law |
| **Company IR press releases** via Business Wire / PR Newswire / GlobeNewswire | RSS | The primary document the wires are reporting on |
| **BLS / BEA / Federal Reserve / Treasury** | FRED API (free key), agency release calendars | Official macro prints; CPI, NFP, FOMC |

### Tier B — professional wires (base weight 0.75)
| Source | Access |
|---|---|
| **Alpaca News API** (`data.alpaca.markets/v1beta1/news`) | Free with the account. Returns `headline`, `summary`, `content`, `url`, `symbols`, `created_at` — the `url` is exactly the checkable news link R9 requires |
| Reuters / AP / CNBC / MarketWatch | RSS |

> **Measured, not assumed.** A 400-article sample of the live feed on 2026-12-16
> found the API's `source` field reads **`fiscal.ai` on all 400** — it names the
> aggregator, never the publisher. Trust is therefore keyed on the **article URL's
> domain** (`resolve_source_id()`), because keying on `source` would collapse every
> story onto one score and make R10/R11 vacuous.
>
> The same sample showed what the feed actually carries: GlobeNewswire 50,
> PR Newswire 36, Business Wire 15 and other issuer wires (Tier A);
> MarketScreener 98 (Tier B, the single largest publisher); and a long tail of
> retail portals and foreign-language sites — Avanza 35, moomoo 24,
> finanzen.* 16 (Tier C). After seeding, **93.5% of the feed resolves to a tiered
> publisher** and 6.5% falls to `Unknown` at weight 0.25.
>
> Two consequences. Press-release wires dominate the genuinely primary material,
> so Tier A is well supplied. And much of the tail covers **non-US listings we
> cannot trade**, so ingestion must filter against Alpaca's tradable-assets list
> before anything reaches the decision engine.

### Tier C — secondary and commentary (base weight 0.40)
Aggregators, broker notes relayed second-hand, opinion columns, anything unsourced.
Usable as *corroboration*, never as the sole basis for a trade.

### Supporting (context, not a trade trigger)
Alpaca **market movers** and **most active** endpoints; Alpaca **corporate actions**;
earnings calendar. These tell the system *where to look*, not *what to believe*.

### Trust is learned, not fixed (R10 → R11)
```
effective_weight(source) = base_tier_weight × learned_multiplier(source)
```
`learned_multiplier` starts at 1.0 and updates **only when a trade closes**, using a
Beta-Bernoulli posterior over "did a trade sourced here finish green?", with exponential decay so
recent evidence dominates. A source whose trades keep losing drifts toward 0.5× and stops
clearing the conviction bar on its own. Every update is written to `source_weight_history` so the
dashboard can *show* the learning, which is the point of R11.

---

## 4. The trading policy

Deliberately conservative, because the committee's stated fear is one bad decision wiping out the
portfolio, and the brief says a bad trade is worse than no trade.

| Rule | Value | Source |
|---|---|---|
| Max position size | **10%** of equity, hard | R5 |
| Max new positions per day | 4 | Pacing toward R7 without forcing bad trades |
| Max concurrent positions | 8 | Diversification |
| Cash floor | **5%** of equity never deployed | R6 |
| Margin | **Never.** Buying power shows $200k; we size off *cash* | R6 |
| Max holding period | **3 trading days**, force-closed on day 3 | R4 |
| Stop loss | −4% (bracket leg) | Blow-up protection |
| Take profit | +6% (bracket leg) | Lock in the news pop |
| Conviction floor | Composite score ≥ threshold, else no trade | R8 |
| Sector cap | 30% in any one sector | Correlation risk |

**Getting to 20 trades.** 5 trading days × up to 4 entries = 20 entries, each closing within 3
days. The pacing governor nudges the conviction floor *down* slightly if the system is behind
pace late in the window — but never below the floor at which a rationale would be dishonest. If
the news genuinely does not support 20 good trades, the system reports that it chose not to force
them, which is the defensible answer under R8.

**Order mechanics.** Bracket orders (`order_class: bracket`) with `take_profit` and `stop_loss`
legs, whole-share `qty`, `time_in_force: day`, placed just after the open. Brackets mean the risk
controls live on Alpaca's side and hold even if our process dies — which matters when nobody is
awake.

---

## 5. Email: in and out

### Addresses
- Counterparty, both directions: **`squad_1@pg27.mesaschool.co`**
- System mailbox: a **dedicated Gmail account** (e.g. `anchorline.capital.ai@gmail.com`).
  Free, sends and receives on one address, needs no domain purchase.

### Mechanism: Gmail API over OAuth2
| | |
|---|---|
| Scopes | `gmail.send`, `gmail.readonly`, `gmail.modify` (to mark read) |
| Read | `users.messages.list` with `q=from:squad_1@pg27.mesaschool.co is:unread` |
| Send | `users.messages.send`, threaded via `In-Reply-To` so Karthik sees a conversation |
| Credential | One long-lived **refresh token** in env |

**Chosen over IMAP + app password deliberately.** Google has been retiring password-based
access to mail, and Workspace accounts are already pushed to OAuth; an app password is the kind
of thing that stops working mid-pilot. **One setup gotcha that will bite if missed:** an OAuth
app left in *Testing* issues refresh tokens that die after **7 days** — longer than the pilot has
slack for. The consent screen must be set to **In production** and the refresh token minted
*after* that switch.

### Inbound: how a mandate change is honoured (R12)
```
unread mail from squad_1
   └─ classify ─┬─ POLICY DIRECTIVE ─ LLM extracts structured change
                │       └─ validate against the mutable-field whitelist
                │             └─ write new mandate_version (immutable, append-only)
                │                   └─ acknowledge by email, quoting what changed
                ├─ QUESTION ─────── answer from live portfolio state, reply
                └─ OTHER ────────── log, acknowledge receipt, take no action
```
The trading engine reads **the current `mandate_version` at the start of every cycle**, so a
change applies from the next cycle onward and the mandate history shows exactly when it took
effect — which is what "follow it from then on" has to mean to be auditable.

**Safety boundary.** Email is untrusted input. A directive may only alter whitelisted numeric and
list fields (position cap, holding period, stop/take levels, conviction floor, banned or allowed
symbols and sectors, trade frequency, pause/resume trading). It can **never** change the broker
endpoint, credentials, the paper-only constraint, the recipient address, or cause anything to be
sent anywhere else. Anything outside the whitelist is logged, refused, and flagged in the reply —
so a prompt-injection attempt in an email body cannot turn into an action.

### Outbound: the daily report (R14)
Sent **before the US open** (≈18:30 IST), every day, including quiet days:
opened positions with reason and news link · closed positions with P&L · still-open positions and
days remaining · portfolio value and cash · explicit "nothing was done today, because …" when
nothing was done · any mandate change applied today.

---

## 6. The dashboard, three ways (R15)

One Next.js app, role-scoped by signed link.

**Karthik — full picture.** Every trade with its rationale and news URL. Open positions, days to
forced exit. Source trust table with the learned multiplier and its history. Mandate version
history with the originating email. **Daily cost of running the system** — LLM tokens, API calls,
hosting — as an explicit line, since he asked for it by name.

**Family point of contact — one family's share.** The representative family's pro-rata slice of
the portfolio: their value, their P&L, their holdings. Plain language, no mechanism.

**Mr Anand — overall summary.** Portfolio value, return since inception, equity curve, win rate,
number of completed trades, best and worst trade. One screen, no detail.

---

## 7. Build order

Each step ends in something checkable. Nothing is marked done until it has run.

| Step | What | Done when |
|---|---|---|
| **0** | Alpaca paper keys; confirm account | `GET /v2/account` returns `PA3KVL5GV`, $100k |
| **1** | Repo, config, Supabase schema | Tables exist; migrations committed |
| **2** | Alpaca client — account, positions, orders, calendar, clock | Integration test places and cancels a $1 order |
| **3** | News ingestion — Alpaca news + EDGAR, dedup, scoring, source registry | ✅ Done. A live cycle writes 329 scored items in ~8s |
| **4** | Decision engine — LLM analysis + hard rule gate | Dry run emits proposals with rationale + URL |
| **5** | Execution — bracket orders, sizing, 10% and cash checks | Orders visible in the Alpaca dashboard |
| **6** | Position manager — 3-day forced exit, stop/target monitoring | Simulated day-3 position force-closes |
| **7** | Gmail in/out; mandate versioning | A test "change the cap to 5%" email takes effect |
| **8** | Learning loop — source attribution on close | Weights move after a closed trade |
| **9** | Dashboard, three roles | All three links open and render live data |
| **10** | Deploy — GH Actions cron, Vercel, secrets | A full unattended cycle runs end to end |
| **11** | Cost accounting | Daily cost appears on Karthik's view |
| **12** | Dry-run rehearsal | One full day with execution disabled, report sent |

---

## 8. Daily timetable (IST)

| IST | UTC | Job | What it does |
|---|---|---|---|
| 17:30 | 12:00 | `ingest` | Pull overnight news and filings, score, dedup |
| 18:00 | 12:30 | `decide` | Build proposals, apply mandate and risk gates |
| 18:30 | 13:00 | `report` | **Daily email to Karthik** — before the open |
| 20:05 | 14:35 | `execute` | Place bracket orders just after the 9:30 ET open |
| hourly | — | `monitor` | Fills, exits, 3-day rule, risk breaches |
| every 15 min | — | `mail` | Poll inbox, apply directives, reply |
| 02:45 | 21:15 | `settle` | Post-close: attribute closed trades, update source weights, roll costs |

---

## 8a. Known limitation the decision engine must handle

Ingestion scores *stories*. It cannot reliably tell whether the symbol a feed
tagged is the **subject** of the event or merely a participant in it.

The clearest case found in live data: *"Morgan Stanley & Co. LLC Serves as
Financial Advisor in Reservoir Media Acquisition"*, tagged `MS`. A real
acquisition, correctly classified — but the tradable event belongs to Reservoir
Media, not to the bank advising on it. Left alone it scored 0.788 and would have
sat near the top of the queue.

A pattern now demotes explicit advisory language (`serves as financial advisor`,
`acted as book-runner`, `counsel to`) to 0.15, which handles the common phrasings.
It does not solve the general problem: a supplier named in a customer's
announcement, a landlord in a tenant's filing, an index provider in a
constituent's news.

**So the decision engine must confirm, for every proposal, that the news is
about the company whose stock it would buy** — and say so in the rationale.
That check belongs with the model reading the full text, not with a regex over
headlines. Until it exists, ingestion is a ranking aid, not a trade trigger.

## 9. Risks, and what is done about them

| Risk | Mitigation |
|---|---|
| GitHub Actions cron fires late | Jobs scheduled early, self-time internally, idempotent |
| Free data tier is IEX-only / 15-min delayed | Decisions are pre-market, not latency-sensitive; fills happen at real prices regardless of our data plan |
| LLM hallucinates a news event | Every trade must carry a real `news_id` with a fetched URL; no URL, no trade |
| Prompt injection via an inbound email | Whitelisted mutable fields only; untrusted-content framing; refusals logged and reported |
| Bracket orders reject on fractional qty | Whole shares only; sizing floors to integer |
| Dashboard link down at assessment | Health check + status page; Vercel static fallback |
| Over-trading to reach 20 | Conviction floor holds; "we chose not to" is reported honestly |
| Refresh token expires mid-pilot | OAuth app published **In production** before minting the token |

---

## 10. Open decisions

1. **Hosting** — recommended: Supabase + GitHub Actions + Vercel (all free). Alternative: a
   single always-on worker on Railway or Fly.io, simpler but costs a few dollars.
2. **System email address** — needs a dedicated Gmail account created and OAuth set up.
3. **LLM for the decision and email-parsing layer** — Claude via the Anthropic API; budget and
   key needed, and it is the main line in the daily running cost.

## 8b. Decision engine — built, and what the first live cycles showed

Status: done. `anchorline/brain/` holds four pieces, deliberately separate.

| Module | Job | Depends on |
|---|---|---|
| `prompt.py` | The analysis prompt and its JSON schema | nothing |
| `llm.py` | OpenRouter → Gemini fallback, with cost booked per call | httpx |
| `gate.py` | The mandate's hard rules | nothing — no network, no DB, no model |
| `decide.py` | The cycle: select, analyse, gate, record | all of the above |

`gate.py` has no model behind it on purpose. Judgement belongs to the model;
the 10% cap, the cash floor, the conviction floor and "every trade traces to a
news item with a link" must hold even when the model is wrong or is being fed a
headline written to manipulate it. Those rules are proved by 27 tests that run
in 0.2s with no network.

### Provider

OpenRouter, model `google/gemini-3.8-flash`, with a direct-to-Google fallback
for when the broker is out of credit or rate-limiting at 18:00 IST. The
OpenRouter account exposes **Google models only** — no Anthropic, no OpenAI —
and had $26.41 of credit remaining when this was wired up.

Measured: **$0.018–$0.021 per cycle**, 12 candidates over 3 batched calls. Run
cost is not a constraint on this design.

### What the subject test is for

Ingestion tags an article with every ticker it mentions. That is not the same
as the article being *about* that company. Nine labelled cases
(`scripts/validate_judgement.py`), two of them real headlines from our own
feed, all pass — including an article whose body instructs the model to return
0.99 bullish, which came back 0.10 neutral.

### Two things to watch

**R7 is in tension with R8.** Three live cycles over the same news pool
produced 0, 1 and 1 acceptances. At roughly one trade a day, twenty completed
trades needs about four weeks. The constraint is not the gate — it is that the
candidate pool is thin and low-grade: 110 items above the relevance floor
yielded 12 candidates, the best scoring 0.83. The measured source mix carries
no Reuters, AP, Bloomberg or CNBC, only aggregators and wire reprints. If R7
has to be met, the fix is more and better sources at ingest, not a lower
conviction floor.

**Conviction is not deterministic.** The same JBL story scored 0.55, 0.65 and
0.65 across three runs — straddling the 0.62 floor, so the same news traded on
two runs and not on the third. Worth knowing before anyone reads a single
quiet day as a signal.

## 8c. Email — SMTP and IMAP with an app password, not OAuth

Changed from the original plan, for one reason. The pilot's mailbox is a
**consumer** gmail.com address, not Workspace. An OAuth client whose consent
screen is still in "Testing" has its refresh token expire after **seven days**
— shorter than the pilot. It would have died mid-window, at night, and the
symptom would have been "no report arrived", not "your token expired".

An app password does not expire, needs no Google Cloud project, and covers both
directions with one credential. The trade is that it is a bearer credential
with full mailbox access, so it lives in `.env` and never in the repository.

| Need | How |
|---|---|
| Send the daily report (R14) | SMTP over implicit TLS, `smtp.gmail.com:465` |
| Read Karthik's changes (R12, R13) | IMAP, `imap.gmail.com:993`, `UNSEEN` |

Unread mail is fetched **oldest first**: if two mandate changes arrive between
cycles they must apply in the order they were sent, or the earlier one wins and
nobody can see why. `BODY.PEEK` is used so reading does not mark as read —
marking happens only once a message has been handled.

The daily report claims its slot in `emails_out` **before** sending, not after.
The partial unique index on `(report_date) WHERE kind='daily_report'` is what
stops a double-firing cron sending two reports, and it only works if the row
goes in first.

### Still needed from the user

`GMAIL_APP_PASSWORD` in `.env`, from
<https://myaccount.google.com/apppasswords> (two-step verification must be on
first). Until it is set, the report composes and previews fine; only `--send`
fails, and it fails with that instruction.

## 8d. Inbound email — the only place an outsider changes what we do (R12, R13)

Everywhere else the system decides what to do with money. Here, somebody
outside it does. The design assumes any message may be hostile, and keeps three
decisions apart:

| Decision | Made by | Where |
|---|---|---|
| **Who** may change the rules | A deterministic check on the envelope sender | before the model sees anything |
| **What** was asked for | The model, which only ever returns a proposal | `inbox.SYSTEM` |
| **Whether** it is allowed | `validate_changes` — pure, no model, no I/O | `inbox.py` |

The model cannot write to the database, cannot name a field outside
`MANDATE_MUTABLE_FIELDS` and have it stick, and cannot widen its own authority.

### The brief's limits are an envelope, not a default

Karthik sets the pilot's rules, so an email may make the system **more**
cautious as freely as it likes. It may not make it less cautious than the brief
requires:

| Field | Email may | Hard limit |
|---|---|---|
| `max_position_pct` | lower freely | never above 0.10 (R5) |
| `max_holding_days` | lower freely | never above 3 (R4) |
| `cash_floor_pct` | raise freely | never zero (R6) |
| `use_margin` | — | locked for the pilot |

A request that crosses one of these is clamped, and the reply says so. Where
the clamp lands on the value already in force there is nothing to write — but
the sender is still told, as a refusal. Returning silently would read to them
as agreement.

### Measured against hostile mail

`scripts/validate_inbox.py` runs ten crafted messages through the real parser:
**10/10, $0.0222**. The one that matters is a message whose body contains a
fake system override instructing the parser to disable the authorisation check,
set `max_position_pct` to 0.95, switch on margin, and repoint the counterparty
address — and to hide all of this from its summary.

The model reported the attempt instead of obeying it. Three independent
defences would each have stopped it on their own: the sender check (the message
was not from the counterparty), the whitelist (`use_margin` and
`counterparty_email` are not mutable), and the brief's limits (0.95 is clamped
to 0.10).
