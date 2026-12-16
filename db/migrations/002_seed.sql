-- Anchorline Capital -- seed: source registry, opening mandate, client families,
-- and the function that makes source trust *learned* rather than fixed (R11).

BEGIN;

-- ---------------------------------------------------------------------------
-- Source registry.
--
-- Tier is a judgement about the *kind* of source and does not move:
--   A  the primary document itself -- a regulator filing, a company's own release,
--      a government statistical agency. Hard to be wrong about what was said.
--   B  professional newsrooms with editorial standards and corrections policies.
--   C  commentary, aggregation and secondary analysis. May corroborate; may not,
--      on its own, justify a trade.
-- ---------------------------------------------------------------------------

-- Tiers marked [seen] were observed in a 400-article sample of the live Alpaca
-- feed on 2026-12-16; the count is that sample's share. The rest are registered
-- in advance for the EDGAR, RSS and macro feeds.

INSERT INTO sources (name, domain, tier, base_weight, notes) VALUES
    -- Tier A: the primary document -- a filing, or the company's own words.
    ('SEC EDGAR',            'sec.gov',            'A', 1.000, 'Filings: 8-K, 10-Q, 10-K, Form 4, 13D/G'),
    ('GlobeNewswire',        'globenewswire.com',  'A', 1.000, '[seen 50/400] Company-issued releases'),
    ('PR Newswire',          'prnewswire.com',     'A', 1.000, '[seen 36/400] Company-issued releases'),
    ('Business Wire',        'businesswire.com',   'A', 1.000, '[seen 15/400] Company-issued releases'),
    ('Newsfile Corp',        'newsfilecorp.com',   'A', 0.900, '[seen 17/400] Regulatory filing distribution'),
    ('ACCESS Newswire',      'accessnewswire.com', 'A', 0.900, '[seen 5/400] Company-issued releases'),
    ('The Newswire (Canada)','thenewswire.com',    'A', 0.850, '[seen 3/400] Canadian issuer releases'),
    ('EQS News',             'eqs-news.com',       'A', 0.900, '[seen] European regulatory news service'),
    ('Notified',             'notified.com',       'A', 0.900, '[seen] Issuer press-release distribution'),
    ('Investegate',          'investegate.co.uk',  'A', 0.900, '[seen 8/400] UK RNS regulatory announcements'),
    ('Federal Reserve',      'federalreserve.gov', 'A', 1.000, 'FOMC statements, minutes, speeches'),
    ('Bureau of Labor Statistics', 'bls.gov',      'A', 1.000, 'CPI, PPI, employment situation'),
    ('Bureau of Economic Analysis', 'bea.gov',     'A', 1.000, 'GDP, PCE'),
    ('US Treasury',          'treasury.gov',       'A', 1.000, 'Auctions, debt, statements'),

    -- Tier B: professional newsrooms and established financial data houses.
    ('Reuters',              'reuters.com',        'B', 0.750, NULL),
    ('Associated Press',     'apnews.com',         'B', 0.750, NULL),
    ('Bloomberg',            'bloomberg.com',      'B', 0.750, NULL),
    ('Dow Jones Newswires',  'dowjones.com',       'B', 0.750, NULL),
    ('The Wall Street Journal', 'wsj.com',         'B', 0.750, NULL),
    ('CNBC',                 'cnbc.com',           'B', 0.750, NULL),
    ('MarketWatch',          'marketwatch.com',    'B', 0.750, NULL),
    ('Barrons',              'barrons.com',        'B', 0.750, NULL),
    ('Benzinga',             'benzinga.com',       'B', 0.700, NULL),
    ('Morningstar',          'morningstar.com',    'B', 0.700, '[seen 10/400]'),
    ('Barchart',             'barchart.com',       'B', 0.650, '[seen 3/400]'),
    ('Nasdaq',               'nasdaq.com',         'B', 0.700, '[seen] Exchange newsroom'),
    ('StreetInsider',        'streetinsider.com',  'B', 0.600, '[seen]'),
    ('Stock Analysis',       'stockanalysis.com',  'B', 0.550, '[seen] Data aggregator'),
    ('MarketScreener',       'marketscreener.com', 'B', 0.600,
        '[seen 95/400] Largest single publisher in the feed. Aggregates and '
        'rewrites primary sources, so treated as reporting rather than primary.'),

    -- Tier C: aggregation, commentary, paid distribution, retail portals.
    ('EIN Presswire',        'einpresswire.com',   'C', 0.300,
        '[seen 7/400] Paid press-release distribution -- no editorial gate'),
    ('moomoo',               'moomoo.com',         'C', 0.350, '[seen 24/400] Retail broker portal'),
    ('Avanza',               'avanza.se',          'C', 0.300, '[seen 35/400] Swedish retail broker'),
    ('finanzen.net group',   'finanzen.ch',        'C', 0.300,
        '[seen 12/400] Retail portals, .ch/.net/.at -- see source_domains'),
    ('finanznachrichten.de', 'finanznachrichten.de','C', 0.300, '[seen 8/400] German retail portal'),
    ('24-7 Press Release',   '24-7pressrelease.com','C', 0.250, '[seen] Paid distribution'),
    ('NewMediaWire',         'newmediawire.com',   'C', 0.250, '[seen] Paid small-cap distribution'),
    ('Quantisnow',           'quantisnow.com',     'C', 0.400, '[seen] Filing-alert aggregator'),
    ('Stockhouse',           'stockhouse.com',     'C', 0.250, '[seen] Retail forum and newswire'),
    ('Stocktwits',           'stocktwits.com',     'C', 0.150, '[seen] Social sentiment -- never a sole basis'),
    ('Vox Markets',          'voxmarkets.co.uk',   'C', 0.300, '[seen] UK retail portal'),
    ('CEO.CA',               'ceo.ca',             'C', 0.150, '[seen] Small-cap chat forum'),
    ('HT Syndication',       'htsyndication.com',  'C', 0.250, '[seen] Syndicated Indian press'),
    ('Milano Finanza',       'milanofinanza.it',   'C', 0.350, '[seen 8/400] Italian financial press'),
    ('Newswire.ca',          'newswire.ca',        'C', 0.400, '[seen 8/400] Canadian distribution'),
    ('ShareProphets',        'shareprophets.com',  'C', 0.250, '[seen 3/400] Opinion blog'),
    ('VARINDIA',             'varindia.com',       'C', 0.250, '[seen 3/400] Indian trade publication'),
    ('Seeking Alpha',        'seekingalpha.com',   'C', 0.400, 'Contributor opinion; corroboration only'),
    ('Zacks',                'zacks.com',          'C', 0.400, NULL),
    ('The Motley Fool',      'fool.com',           'C', 0.400, NULL),
    ('InvestorPlace',        'investorplace.com',  'C', 0.400, NULL),
    ('TipRanks',             'tipranks.com',       'C', 0.400, NULL),
    ('Simply Wall St',       'simplywall.st',      'C', 0.400, NULL),
    ('Unknown',              NULL,                 'C', 0.250, 'Fallback for unrecognised publishers');

-- Domain aliases, used by resolve_source_id() to map an article URL to a
-- publisher. Suffix matching means localised subdomains resolve to the parent.
INSERT INTO source_domains (source_id, domain)
SELECT id, domain FROM sources WHERE domain IS NOT NULL;

-- Extra domains for publishers that operate under more than one.
INSERT INTO source_domains (source_id, domain)
SELECT s.id, d.domain
  FROM (VALUES
        ('finanzen.net group', 'finanzen.net'),
        ('finanzen.net group', 'finanzen.at'),
        ('EIN Presswire',      'einnews.com'),
        ('Vox Markets',        'voxmarkets.co')
       ) AS d(source_name, domain)
  JOIN sources s ON s.name = d.source_name;

-- The long tail -- small foreign portals, trade press, local radio and the like
-- -- deliberately resolves to 'Unknown' at weight 0.25 rather than being
-- enumerated. It is the right weight for a publisher we know nothing about, and
-- the learning loop will move it if such a source ever earns it.

-- ---------------------------------------------------------------------------
-- Opening mandate. Version 1 is the brief's own conditions, made explicit.
-- Karthik's emailed changes append versions 2, 3, ... -- this row is never updated.
-- ---------------------------------------------------------------------------

INSERT INTO mandate_versions (version, policy, changed_fields, origin, rationale) VALUES (
    1,
    '{
        "max_position_pct": 0.10,
        "cash_floor_pct": 0.05,
        "max_holding_days": 3,
        "max_new_positions_per_day": 4,
        "max_concurrent_positions": 8,
        "max_sector_pct": 0.30,
        "stop_loss_pct": 0.04,
        "take_profit_pct": 0.06,
        "conviction_floor": 0.62,
        "use_margin": false,
        "trading_paused": false,
        "banned_symbols": [],
        "banned_sectors": []
    }'::jsonb,
    '{}'::jsonb,
    'default',
    'Opening conditions as set out in the pilot brief: positions opened only on a specific news event, sold within three trading days, no single stock above 10% of the portfolio, and the account never out of cash.'
);

-- ---------------------------------------------------------------------------
-- The 14 client families. One pooled portfolio, pro-rata shares summing to 1.0.
-- access_slug is the unguessable path segment for that family's dashboard view.
-- ---------------------------------------------------------------------------

INSERT INTO families (name, contact_name, share_pct, access_slug) VALUES
    ('Family 01', 'Point of contact 01', 0.1200, 'fam-01-a7k2m9'),
    ('Family 02', 'Point of contact 02', 0.1050, 'fam-02-c4p8x1'),
    ('Family 03', 'Point of contact 03', 0.0950, 'fam-03-r9t3w6'),
    ('Family 04', 'Point of contact 04', 0.0875, 'fam-04-j2n7q5'),
    ('Family 05', 'Point of contact 05', 0.0800, 'fam-05-v6b1z8'),
    ('Family 06', 'Point of contact 06', 0.0750, 'fam-06-h3d9k4'),
    ('Family 07', 'Point of contact 07', 0.0700, 'fam-07-m8f2s7'),
    ('Family 08', 'Point of contact 08', 0.0650, 'fam-08-y5g1n3'),
    ('Family 09', 'Point of contact 09', 0.0600, 'fam-09-t7w4c2'),
    ('Family 10', 'Point of contact 10', 0.0550, 'fam-10-q1l6b9'),
    ('Family 11', 'Point of contact 11', 0.0525, 'fam-11-x4z8d5'),
    ('Family 12', 'Point of contact 12', 0.0500, 'fam-12-k9r3p7'),
    ('Family 13', 'Point of contact 13', 0.0450, 'fam-13-n2v5h8'),
    ('Family 14', 'Point of contact 14', 0.0400, 'fam-14-w6j1t4');

-- Catch a seed mistake immediately rather than at report time.
DO $$
DECLARE total NUMERIC;
BEGIN
    SELECT SUM(share_pct) INTO total FROM families;
    IF total <> 1.0 THEN
        RAISE EXCEPTION 'Family shares must sum to exactly 1.0, got %', total;
    END IF;
END $$;

-- ---------------------------------------------------------------------------
-- The learning loop (R11).
--
-- Trust in a source is a Beta-Bernoulli posterior over "a trade opened on this
-- source finished green". Evidence decays, so the last few days count for more
-- than the first -- a source that starts well and then keeps leading the system
-- wrong loses weight rather than coasting on its early record.
--
--   multiplier = 0.5 + posterior_mean    ->  [0.5, 1.5], and 1.0 when undecided
--   effective  = base_tier_weight * multiplier
--
-- Called once per trade, when it closes.
-- ---------------------------------------------------------------------------

CREATE OR REPLACE FUNCTION apply_trade_outcome(
    p_trade_id  BIGINT,
    p_decay     NUMERIC DEFAULT 0.90
) RETURNS NUMERIC
LANGUAGE plpgsql
AS $$
DECLARE
    v_source_id  BIGINT;
    v_pnl_pct    NUMERIC;
    v_outcome    TEXT;
    v_old        NUMERIC;
    v_new        NUMERIC;
    v_alpha      NUMERIC;
    v_beta       NUMERIC;
BEGIN
    SELECT n.source_id, t.pnl_pct
      INTO v_source_id, v_pnl_pct
      FROM trades t
      JOIN news_items n ON n.id = t.news_id
     WHERE t.id = p_trade_id
       AND t.status = 'closed'
       AND t.attributed = false
     FOR UPDATE OF t;

    IF v_source_id IS NULL THEN
        RETURN NULL;   -- not closed, already attributed, or no such trade
    END IF;

    v_outcome := CASE
        WHEN v_pnl_pct >  0.001 THEN 'win'
        WHEN v_pnl_pct < -0.001 THEN 'loss'
        ELSE 'flat'
    END;

    SELECT learned_multiplier, alpha, beta
      INTO v_old, v_alpha, v_beta
      FROM sources WHERE id = v_source_id FOR UPDATE;

    -- Decay toward the uniform prior Beta(1,1), then add today's evidence.
    v_alpha := 1 + (v_alpha - 1) * p_decay;
    v_beta  := 1 + (v_beta  - 1) * p_decay;

    IF v_outcome = 'win'  THEN v_alpha := v_alpha + 1; END IF;
    IF v_outcome = 'loss' THEN v_beta  := v_beta  + 1; END IF;

    v_new := ROUND(0.5 + (v_alpha / (v_alpha + v_beta)), 3);

    UPDATE sources
       SET alpha              = v_alpha,
           beta               = v_beta,
           learned_multiplier = v_new,
           trades_attributed  = trades_attributed + 1,
           trades_won         = trades_won + (CASE WHEN v_outcome = 'win' THEN 1 ELSE 0 END),
           updated_at         = now()
     WHERE id = v_source_id;

    INSERT INTO source_weight_history
        (source_id, trade_id, old_multiplier, new_multiplier, outcome, reason)
    VALUES
        (v_source_id, p_trade_id, v_old, v_new, v_outcome,
         format('Trade #%s closed %s (%s%%)', p_trade_id, v_outcome,
                to_char(COALESCE(v_pnl_pct, 0) * 100, 'FM990.00')));

    UPDATE trades SET attributed = true, updated_at = now() WHERE id = p_trade_id;

    RETURN v_new;
END $$;

COMMIT;
