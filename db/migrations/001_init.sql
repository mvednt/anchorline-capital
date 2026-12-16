-- Anchorline Capital -- pilot schema (vanilla Postgres 15+).
--
-- Design notes that matter to the brief:
--   * trades.news_id is NOT NULL. A position cannot exist in this database without
--     the news event that caused it. That is requirement R3/R9 enforced by the
--     schema rather than by convention.
--   * mandate_versions is append-only. Karthik's emailed changes create new rows;
--     nothing is ever updated in place, so "follow it from then on" is auditable.
--   * source trust is split: an immutable tier base_weight plus a learned
--     multiplier, with every change to the multiplier journalled.

BEGIN;

-- ---------------------------------------------------------------------------
-- Mandate: the pilot's operating conditions, versioned.
-- ---------------------------------------------------------------------------

CREATE TABLE mandate_versions (
    id              BIGSERIAL PRIMARY KEY,
    version         INTEGER     NOT NULL UNIQUE,
    policy          JSONB       NOT NULL,      -- the complete effective policy
    changed_fields  JSONB       NOT NULL DEFAULT '{}'::jsonb,
    origin          TEXT        NOT NULL CHECK (origin IN ('default', 'email', 'manual')),
    origin_email_id BIGINT,                    -- FK added after emails_in exists
    rationale       TEXT        NOT NULL,
    effective_from  TIMESTAMPTZ NOT NULL DEFAULT now(),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

COMMENT ON TABLE mandate_versions IS
    'Append-only. The engine reads the highest version at the start of every cycle.';

-- ---------------------------------------------------------------------------
-- Sources and their trust, which is learned (R10, R11).
-- ---------------------------------------------------------------------------

CREATE TABLE sources (
    id                  BIGSERIAL PRIMARY KEY,
    name                TEXT        NOT NULL UNIQUE,
    domain              TEXT,
    tier                CHAR(1)     NOT NULL CHECK (tier IN ('A', 'B', 'C')),
    base_weight         NUMERIC(4,3) NOT NULL CHECK (base_weight BETWEEN 0 AND 1),

    -- Beta-Bernoulli posterior over "a trade from this source finished green".
    -- Starts at Beta(1,1) -- a uniform prior, i.e. no opinion yet.
    alpha               NUMERIC(8,3) NOT NULL DEFAULT 1.0,
    beta                NUMERIC(8,3) NOT NULL DEFAULT 1.0,
    learned_multiplier  NUMERIC(4,3) NOT NULL DEFAULT 1.0
                            CHECK (learned_multiplier BETWEEN 0 AND 2),

    trades_attributed   INTEGER     NOT NULL DEFAULT 0,
    trades_won          INTEGER     NOT NULL DEFAULT 0,
    notes               TEXT,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- A source publishes under one or more domains, and a feed may relabel it.
--
-- This matters more than it looks. Alpaca's news API reports `source` as the
-- aggregator ("fiscal.ai") for every article it serves, never the publisher --
-- verified against 400 live articles, all 400 identical. Keying trust on that
-- field would give every story one shared score and make the learning
-- requirement vacuous. The publisher is recoverable only from the article URL,
-- so that is what we key on.
CREATE TABLE source_domains (
    id          BIGSERIAL PRIMARY KEY,
    source_id   BIGINT NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    domain      TEXT   NOT NULL UNIQUE
);

CREATE INDEX source_domains_source_idx ON source_domains (source_id);

-- Resolve a publisher from an article URL by longest matching domain suffix,
-- so "de.marketscreener.com" finds "marketscreener.com". Falls back to the
-- 'Unknown' source, which carries a deliberately low weight.
CREATE OR REPLACE FUNCTION resolve_source_id(p_url TEXT)
RETURNS BIGINT
LANGUAGE sql
STABLE
AS $$
    SELECT COALESCE(
        (SELECT sd.source_id
           FROM source_domains sd
          WHERE lower(split_part(split_part(regexp_replace(p_url, '^https?://', ''), '/', 1), ':', 1))
                    LIKE '%' || sd.domain
          ORDER BY length(sd.domain) DESC
          LIMIT 1),
        (SELECT id FROM sources WHERE name = 'Unknown')
    );
$$;

-- The number the decision engine actually uses.
CREATE VIEW source_effective_weight AS
    SELECT id, name, tier, base_weight, learned_multiplier,
           ROUND(base_weight * learned_multiplier, 4) AS effective_weight,
           trades_attributed, trades_won
    FROM sources;

CREATE TABLE source_weight_history (
    id              BIGSERIAL PRIMARY KEY,
    source_id       BIGINT      NOT NULL REFERENCES sources(id),
    trade_id        BIGINT,                    -- FK added after trades exists
    old_multiplier  NUMERIC(4,3) NOT NULL,
    new_multiplier  NUMERIC(4,3) NOT NULL,
    outcome         TEXT        NOT NULL CHECK (outcome IN ('win', 'loss', 'flat')),
    reason          TEXT        NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------------------
-- News and filings.
-- ---------------------------------------------------------------------------

CREATE TABLE news_items (
    id              BIGSERIAL PRIMARY KEY,
    feed            TEXT        NOT NULL CHECK (feed IN ('alpaca', 'edgar', 'rss', 'macro')),
    external_id     TEXT,                      -- the feed's own id, where it has one
    source_id       BIGINT      NOT NULL REFERENCES sources(id),

    headline        TEXT        NOT NULL,
    summary         TEXT,
    content         TEXT,
    url             TEXT        NOT NULL,      -- the link an assessor will follow
    symbols         TEXT[]      NOT NULL DEFAULT '{}',
    published_at    TIMESTAMPTZ NOT NULL,
    fetched_at      TIMESTAMPTZ NOT NULL DEFAULT now(),

    event_type      TEXT,                      -- earnings | guidance | m&a | 8-K | macro | ...
    relevance       NUMERIC(4,3),              -- 0..1, scored at ingest
    dedup_hash      TEXT        NOT NULL,      -- same story across feeds collapses here
    raw             JSONB,

    CONSTRAINT news_items_url_not_blank CHECK (length(trim(url)) > 0)
);

CREATE UNIQUE INDEX news_items_dedup_idx ON news_items (dedup_hash);
CREATE INDEX news_items_published_idx   ON news_items (published_at DESC);
CREATE INDEX news_items_symbols_idx     ON news_items USING GIN (symbols);

-- ---------------------------------------------------------------------------
-- Decisions: everything considered, including what was rejected and why.
-- Keeping the rejections is what lets a quiet day be explained rather than
-- merely reported (R8, R14).
-- ---------------------------------------------------------------------------

CREATE TABLE decisions (
    id                  BIGSERIAL PRIMARY KEY,
    cycle_date          DATE        NOT NULL,
    symbol              TEXT        NOT NULL,
    action              TEXT        NOT NULL CHECK (action IN ('buy', 'sell', 'hold')),
    conviction          NUMERIC(4,3) NOT NULL CHECK (conviction BETWEEN 0 AND 1),
    rationale           TEXT        NOT NULL,
    news_id             BIGINT      NOT NULL REFERENCES news_items(id),
    mandate_version     INTEGER     NOT NULL,

    accepted            BOOLEAN     NOT NULL,
    rejection_reason    TEXT,                  -- null iff accepted

    llm_model           TEXT,
    input_tokens        INTEGER     NOT NULL DEFAULT 0,
    output_tokens       INTEGER     NOT NULL DEFAULT 0,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),

    CONSTRAINT decisions_rejection_consistency
        CHECK ((accepted AND rejection_reason IS NULL)
            OR (NOT accepted AND rejection_reason IS NOT NULL))
);

CREATE INDEX decisions_cycle_idx ON decisions (cycle_date DESC);

-- ---------------------------------------------------------------------------
-- Trades. The heart of the audit trail.
-- ---------------------------------------------------------------------------

CREATE TABLE trades (
    id                  BIGSERIAL PRIMARY KEY,
    symbol              TEXT        NOT NULL,
    side                TEXT        NOT NULL CHECK (side IN ('buy', 'sell')),
    qty                 INTEGER     NOT NULL CHECK (qty > 0),

    -- why this trade exists at all; NOT NULL is the point (R3)
    news_id             BIGINT      NOT NULL REFERENCES news_items(id),
    decision_id         BIGINT      NOT NULL REFERENCES decisions(id),
    rationale           TEXT        NOT NULL,
    mandate_version     INTEGER     NOT NULL,

    entry_order_id      TEXT        NOT NULL UNIQUE,
    entry_price         NUMERIC(14,4),
    entry_at            TIMESTAMPTZ,
    entry_value         NUMERIC(14,2),
    pct_of_portfolio    NUMERIC(6,4),          -- checked against the 10% cap (R5)

    take_profit_price   NUMERIC(14,4),
    stop_loss_price     NUMERIC(14,4),

    exit_order_id       TEXT,
    exit_price          NUMERIC(14,4),
    exit_at             TIMESTAMPTZ,
    exit_reason         TEXT CHECK (exit_reason IN
                            ('take_profit', 'stop_loss', 'max_holding_days',
                             'mandate_change', 'risk_breach', 'manual')),

    -- R4: the hard deadline, computed from the Alpaca trading calendar
    must_exit_by        DATE        NOT NULL,

    status              TEXT        NOT NULL DEFAULT 'pending'
                            CHECK (status IN ('pending', 'open', 'closed', 'cancelled', 'rejected')),
    pnl                 NUMERIC(14,2),
    pnl_pct             NUMERIC(8,4),

    attributed          BOOLEAN     NOT NULL DEFAULT false,  -- has it fed the learning loop?
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX trades_status_idx      ON trades (status);
CREATE INDEX trades_must_exit_idx   ON trades (must_exit_by) WHERE status = 'open';
CREATE INDEX trades_symbol_idx      ON trades (symbol);

ALTER TABLE source_weight_history
    ADD CONSTRAINT source_weight_history_trade_fk
    FOREIGN KEY (trade_id) REFERENCES trades(id);

-- ---------------------------------------------------------------------------
-- Email, both directions (R12, R13, R14).
-- ---------------------------------------------------------------------------

CREATE TABLE emails_in (
    id                  BIGSERIAL PRIMARY KEY,
    gmail_message_id    TEXT        NOT NULL UNIQUE,
    gmail_thread_id     TEXT,
    from_addr           TEXT        NOT NULL,
    subject             TEXT,
    body                TEXT,
    received_at         TIMESTAMPTZ NOT NULL,

    classification      TEXT        NOT NULL CHECK (classification IN
                            ('policy_directive', 'question', 'other', 'unparseable')),
    parsed_directive    JSONB,
    applied             BOOLEAN     NOT NULL DEFAULT false,
    refused_fields      JSONB       NOT NULL DEFAULT '[]'::jsonb,  -- outside the whitelist
    mandate_version_id  BIGINT      REFERENCES mandate_versions(id),
    reply_sent_at       TIMESTAMPTZ,
    processed_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);

ALTER TABLE mandate_versions
    ADD CONSTRAINT mandate_versions_email_fk
    FOREIGN KEY (origin_email_id) REFERENCES emails_in(id);

CREATE TABLE emails_out (
    id                  BIGSERIAL PRIMARY KEY,
    gmail_message_id    TEXT,
    to_addr             TEXT        NOT NULL,
    subject             TEXT        NOT NULL,
    body                TEXT        NOT NULL,
    kind                TEXT        NOT NULL CHECK (kind IN
                            ('daily_report', 'acknowledgement', 'answer', 'alert')),
    in_reply_to         BIGINT      REFERENCES emails_in(id),
    report_date         DATE,
    sent_at             TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- One daily report per day, so a re-run cannot double-send.
CREATE UNIQUE INDEX emails_out_daily_report_idx
    ON emails_out (report_date) WHERE kind = 'daily_report';

-- ---------------------------------------------------------------------------
-- Operations: job idempotency, cost accounting, portfolio history.
-- ---------------------------------------------------------------------------

CREATE TABLE job_runs (
    id              BIGSERIAL PRIMARY KEY,
    job_name        TEXT        NOT NULL,
    idempotency_key TEXT        NOT NULL UNIQUE,   -- e.g. 'execute:2026-12-17'
    started_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at     TIMESTAMPTZ,
    status          TEXT        NOT NULL DEFAULT 'running'
                        CHECK (status IN ('running', 'succeeded', 'failed', 'skipped')),
    detail          JSONB,
    error           TEXT
);

-- Karthik asked for the cost of running the system each day (R15).
CREATE TABLE costs (
    id              BIGSERIAL PRIMARY KEY,
    day             DATE        NOT NULL,
    category        TEXT        NOT NULL CHECK (category IN ('llm', 'data', 'hosting', 'other')),
    description     TEXT        NOT NULL,
    amount_usd      NUMERIC(10,4) NOT NULL DEFAULT 0,
    input_tokens    INTEGER     NOT NULL DEFAULT 0,
    output_tokens   INTEGER     NOT NULL DEFAULT 0,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX costs_day_idx ON costs (day DESC);

CREATE TABLE portfolio_snapshots (
    id              BIGSERIAL PRIMARY KEY,
    captured_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    equity          NUMERIC(14,2) NOT NULL,
    cash            NUMERIC(14,2) NOT NULL,
    long_market_value NUMERIC(14,2) NOT NULL DEFAULT 0,
    day_pnl         NUMERIC(14,2),
    total_pnl       NUMERIC(14,2),
    open_positions  JSONB       NOT NULL DEFAULT '[]'::jsonb
);

CREATE INDEX portfolio_snapshots_idx ON portfolio_snapshots (captured_at DESC);

-- ---------------------------------------------------------------------------
-- The 14 client families, for the per-family dashboard view (R15).
-- Shares are pro-rata slices of one pooled portfolio.
-- ---------------------------------------------------------------------------

CREATE TABLE families (
    id              BIGSERIAL PRIMARY KEY,
    name            TEXT        NOT NULL UNIQUE,
    contact_name    TEXT        NOT NULL,
    share_pct       NUMERIC(6,4) NOT NULL CHECK (share_pct > 0 AND share_pct <= 1),
    access_slug     TEXT        NOT NULL UNIQUE,   -- unguessable dashboard path
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

COMMIT;
