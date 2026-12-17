# Anchorline Capital — the news-driven pilot

**Live dashboard: <https://anchorline-capital-lilac.vercel.app>**

A paper-trading system that runs unattended. It reads the news, decides whether
any of it is worth acting on, places orders through Alpaca's **paper** account,
closes every position inside three trading days, and writes to the investment
head before the US open each morning — including on the days it did nothing.

Anchorline Capital is a family office in Coimbatore. The US market opens at
about 20:00 IST and closes at 02:30 IST, so nobody is awake for any of it. That
single fact is what shapes the design: there is no step anywhere that waits for
a human.

> **Paper only.** No live account, no real money. The configuration layer
> refuses to start against any Alpaca endpoint other than
> `paper-api.alpaca.markets`, and no secret can move it — see
> [`anchorline/config.py`](anchorline/config.py).

## The rules it has to keep

The pilot's conditions are the investment head's, not ours. The ones with teeth:

| | Rule | Where it is enforced |
|---|---|---|
| R3 | Every position opens because of a specific news event | [`brain/decide.py`](anchorline/brain/decide.py) |
| R4 | Every position sold within 3 trading days | [`brain/positions.py`](anchorline/brain/positions.py), hourly monitor |
| R5 | No single stock above 10% of the portfolio | mandate check, pre-trade |
| — | No single sector above 30%, and no banned sector | [`data/sectors.py`](anchorline/data/sectors.py), via SEC filings |
| R6 | Never run out of cash | mandate check, pre-trade |
| R9 | A written, checkable reason per trade, naming the news | stored with the decision, shown on the dashboard |
| R11 | Learn after a trade closes — bad sources count for less | `source_weight_history` |
| R12 | A mailed change to the conditions is followed from then on | inbox job, every 15 minutes |
| R14 | A report before the US open, quiet days included | premarket job |

R8 is the one worth naming on its own: *a trade without a good reason is worse
than no trade*. Doing nothing is a valid outcome and is reported as one.

## How it runs

GitHub Actions is the scheduler — four cron workflows over a shared pipeline in
[`.github/workflows/`](.github/workflows/). State lives in hosted Postgres.
The dashboard is a Next.js app in [`web/`](web/) that reads a committed
snapshot rather than querying the database at request time, so the link opens
whether or not anything else is healthy.

Vercel builds the dashboard from this repository on every push to `main`. There
is no deployment token anywhere in the pipeline.

```bash
python scripts/preflight.py --github   # checks only; nothing is sent or spent
```

## Where to read further

- [`docs/PLAN.md`](docs/PLAN.md) — the brief decoded into 17 requirements, and the design
- [`docs/OPERATIONS.md`](docs/OPERATIONS.md) — running it: secrets, schedules, failure modes
- [`docs/SUBMISSION.md`](docs/SUBMISSION.md) — what goes on the submission form
