-- ---------------------------------------------------------------------------
-- 004: what business each symbol is in, so the sector mandate can be enforced.
--
-- The gate has always carried max_sector_pct and banned_sectors, and has never
-- been able to apply either, because nothing in the pilot knew a company's
-- industry. It said so out loud rather than pretending -- unenforceable_rules()
-- reported both every cycle -- but an accepted-and-ignored rule is still the
-- worst kind. Both fields are mutable by email, so Karthik could have sent
-- "no more than 30% in one sector" (R12), had it acknowledged, and watched the
-- book concentrate anyway.
--
-- The SEC publishes a Standard Industrial Classification code for every filer,
-- and the pilot is already an EDGAR client. This table is the local cache of
-- that lookup: one request per symbol, once, rather than per cycle.
--
-- Caching is not only about politeness to the SEC. A classification that can
-- change between the decision and the order is a classification that cannot be
-- audited afterwards, and R9 asks for reasons that stay checkable. Resolving a
-- symbol once and keeping the answer means the sector that justified a trade is
-- still the sector on record when somebody asks about it in February.
--
-- fetched_at records when, so the cache can be refreshed deliberately one day
-- without anyone having to guess how stale it is. Nothing expires on its own:
-- a company's SIC code changes rarely, and silently re-fetching mid-pilot would
-- reintroduce exactly the drift the cache exists to prevent.
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS symbol_sectors (
    symbol              TEXT        PRIMARY KEY,
    cik                 BIGINT,
    sic                 TEXT,
    sic_description     TEXT,

    -- The sector the SIC code maps to, as anchorline.data.sectors decides it.
    -- Stored rather than derived on read so that a later change to the mapping
    -- table cannot silently rewrite the reasoning behind trades already made.
    sector              TEXT        NOT NULL,

    -- True when the SEC had no classification for this ticker -- an ADR, an
    -- ETF, a shell, or a filer absent from the published ticker file. Kept
    -- distinct from "we have not looked yet", which is the absence of a row:
    -- without the distinction the resolver would re-ask the SEC about the same
    -- unlisted symbols on every cycle, forever.
    unresolved          BOOLEAN     NOT NULL DEFAULT FALSE,

    fetched_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS symbol_sectors_sector_idx ON symbol_sectors (sector);
