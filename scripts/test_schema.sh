#!/usr/bin/env bash
# Self-contained schema verification.
#
# Spins up a throwaway Postgres cluster, applies the migrations, asserts that the
# constraints actually refuse the things the pilot brief forbids, exercises the
# source-trust learning loop, then tears the cluster down.
#
#   ./scripts/test_schema.sh
#
# Needs postgresql@16 (or any Postgres 15+) on PATH.

set -euo pipefail

# Postgres on macOS aborts at startup without a sane locale.
export LC_ALL=C LANG=C

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PGDIR="$(mktemp -d "${TMPDIR:-/tmp}/anchorline-pgtest.XXXXXX")"
PGPORT=54399
DB=anchorline_test

if [ -d /opt/homebrew/opt/postgresql@16/bin ]; then
    export PATH="/opt/homebrew/opt/postgresql@16/bin:$PATH"
fi

cleanup() {
    pg_ctl -D "$PGDIR/data" stop -m immediate >/dev/null 2>&1 || true
    rm -rf "$PGDIR"
}
trap cleanup EXIT

psqlq() { psql -h "$PGDIR" -p "$PGPORT" -U postgres -d "$DB" -v ON_ERROR_STOP=1 -q "$@"; }
psqlv() { psql -h "$PGDIR" -p "$PGPORT" -U postgres -d "$DB" -At "$@" 2>&1; }

fail=0
# Asserts that a statement is REJECTED. The brief's rules are only real if the
# database refuses to store a violation.
#
# psql exits non-zero on a rejected statement, which is the outcome we *want*
# here -- so capture the output first rather than piping, because `set -o
# pipefail` would otherwise report the expected failure as a test failure.
refuses() {
    local label="$1" sql="$2" out
    out=$(psqlv -c "$sql" || true)
    if printf '%s' "$out" | grep -q 'ERROR'; then
        echo "  ok    $label"
    else
        echo "  FAIL  $label -- the database accepted it"
        fail=1
    fi
}
accepts() {
    local label="$1" sql="$2" out
    out=$(psqlv -c "$sql" || true)
    if printf '%s' "$out" | grep -q 'ERROR'; then
        echo "  FAIL  $label -- the database refused it: $out"
        fail=1
    else
        echo "  ok    $label"
    fi
}
equals() {
    local label="$1" actual="$2" expected="$3"
    if [ "$actual" = "$expected" ]; then
        echo "  ok    $label ($actual)"
    else
        echo "  FAIL  $label -- expected $expected, got $actual"
        fail=1
    fi
}

echo "Starting throwaway Postgres in $PGDIR"
initdb -D "$PGDIR/data" -U postgres --auth=trust -E UTF8 --locale=C >/dev/null
pg_ctl -D "$PGDIR/data" \
       -o "-p $PGPORT -k $PGDIR -c listen_addresses=''" \
       -l "$PGDIR/log" start >/dev/null
sleep 2
createdb -h "$PGDIR" -p "$PGPORT" -U postgres "$DB"

echo
echo "Applying migrations"
psqlq -f "$REPO_ROOT/db/migrations/001_init.sql"
psqlq -f "$REPO_ROOT/db/migrations/002_seed.sql"
echo "  ok    001_init.sql"
echo "  ok    002_seed.sql"

echo
echo "Seed sanity"
equals "source registry populated" "$(psqlv -c 'select count(*) from sources;')" "53"
equals "every named source has a domain" \
    "$(psqlv -c "select count(*) from sources s where s.name<>'Unknown'
                 and not exists (select 1 from source_domains d where d.source_id=s.id);")" "0"
equals "14 client families"        "$(psqlv -c 'select count(*) from families;')" "14"
equals "family shares sum to 1"    "$(psqlv -c 'select sum(share_pct) from families;')" "1.0000"
equals "mandate starts at v1"      "$(psqlv -c 'select max(version) from mandate_versions;')" "1"
equals "position cap is 10%"       "$(psqlv -c "select policy->>'max_position_pct' from mandate_versions where version=1;")" "0.10"
equals "holding limit is 3 days"   "$(psqlv -c "select policy->>'max_holding_days' from mandate_versions where version=1;")" "3"

# Minimum rows needed to attempt a trade.
psqlq -c "insert into news_items (feed,source_id,headline,url,published_at,dedup_hash)
          values ('edgar',1,'Acme 8-K','https://sec.gov/x',now(),'h1');"
psqlq -c "insert into decisions (cycle_date,symbol,action,conviction,rationale,news_id,mandate_version,accepted)
          values (current_date,'ACME','buy',0.8,'8-K: CEO departure',1,1,true);"

echo
echo "The brief's rules, as constraints"
refuses "a trade with no news event is refused (R3/R9)" \
    "insert into trades (symbol,side,qty,news_id,decision_id,rationale,mandate_version,entry_order_id,must_exit_by)
     values ('ACME','buy',10,NULL,1,'r',1,'o-null',current_date);"
refuses "an accepted decision cannot carry a rejection reason" \
    "insert into decisions (cycle_date,symbol,action,conviction,rationale,news_id,mandate_version,accepted,rejection_reason)
     values (current_date,'X','buy',0.5,'r',1,1,true,'too risky');"
refuses "a rejected decision must say why (R8/R14)" \
    "insert into decisions (cycle_date,symbol,action,conviction,rationale,news_id,mandate_version,accepted)
     values (current_date,'X','buy',0.5,'r',1,1,false);"
refuses "a news item with a blank url is refused (R9)" \
    "insert into news_items (feed,source_id,headline,url,published_at,dedup_hash)
     values ('rss',1,'No link','   ',now(),'h-blank');"
refuses "the same story twice collapses to one row" \
    "insert into news_items (feed,source_id,headline,url,published_at,dedup_hash)
     values ('alpaca',1,'Acme dupe','https://benzinga.com/x',now(),'h1');"
refuses "a zero-quantity trade is refused" \
    "insert into trades (symbol,side,qty,news_id,decision_id,rationale,mandate_version,entry_order_id,must_exit_by)
     values ('ACME','buy',0,1,1,'r',1,'o-zero',current_date);"
accepts "a properly sourced trade is stored" \
    "insert into trades (symbol,side,qty,news_id,decision_id,rationale,mandate_version,entry_order_id,must_exit_by)
     values ('ACME','buy',10,1,1,'8-K: CEO departure',1,'o-good',current_date+3);"

echo
echo "Idempotency, so a double cron fire is harmless"
psqlq -c "insert into job_runs (job_name,idempotency_key) values ('execute','execute:2026-12-17');"
refuses "the same job cannot run twice for one day" \
    "insert into job_runs (job_name,idempotency_key) values ('execute','execute:2026-12-17');"
psqlq -c "insert into emails_out (to_addr,subject,body,kind,report_date)
          values ('squad_1@pg27.mesaschool.co','Report','b','daily_report',current_date);"
refuses "only one daily report per day can be sent (R14)" \
    "insert into emails_out (to_addr,subject,body,kind,report_date)
     values ('squad_1@pg27.mesaschool.co','Dupe','b','daily_report',current_date);"

echo
echo "Publisher is resolved from the URL, not the feed's source field"
# Alpaca labels every article "fiscal.ai"; the real publisher is in the URL.
resolves() {
    local label="$1" url="$2" expected="$3"
    local got
    got=$(psqlv -c "select name from sources where id = resolve_source_id('$url');")
    equals "$label" "$got" "$expected"
}
resolves "a GlobeNewswire release" \
    "https://www.globenewswire.com/news-release/2026/12/16/abc.html" "GlobeNewswire"
resolves "a localised subdomain resolves to its parent" \
    "https://de.marketscreener.com/news/xyz" "MarketScreener"
resolves "an EDGAR filing" \
    "https://www.sec.gov/Archives/edgar/data/320193/000.htm" "SEC EDGAR"
resolves "a paid-distribution release is still identified" \
    "https://www.einpresswire.com/article/12345/headline" "EIN Presswire"
resolves "an unrecognised publisher falls back to Unknown" \
    "https://some-random-stock-blog.example/post/1" "Unknown"
equals "the fallback carries a low weight" \
    "$(psqlv -c "select effective_weight from source_effective_weight where name='Unknown';")" "0.2500"

echo
echo "Source trust is learned, not fixed (R10/R11)"
psqlq <<'SQL'
DO $$
DECLARE
    v_bad  BIGINT := (SELECT id FROM sources WHERE name = 'Seeking Alpha');
    v_good BIGINT := (SELECT id FROM sources WHERE name = 'SEC EDGAR');
    v_news BIGINT; v_dec BIGINT; v_trade BIGINT; i INT; cfg RECORD;
BEGIN
    FOR cfg IN SELECT * FROM (VALUES (v_bad,'BAD',-0.035::numeric),
                                     (v_good,'GUD', 0.052::numeric)) AS t(src,sym,pnl)
    LOOP
        FOR i IN 1..6 LOOP
            INSERT INTO news_items (feed, source_id, headline, url, published_at, dedup_hash)
            VALUES ('rss', cfg.src, cfg.sym||' story '||i,
                    'https://example.com/'||cfg.sym||i,
                    now() - (i||' days')::interval, cfg.sym||'-hash-'||i)
            RETURNING id INTO v_news;

            INSERT INTO decisions (cycle_date, symbol, action, conviction, rationale,
                                   news_id, mandate_version, accepted)
            VALUES (current_date, cfg.sym, 'buy', 0.70, 'simulated', v_news, 1, true)
            RETURNING id INTO v_dec;

            INSERT INTO trades (symbol, side, qty, news_id, decision_id, rationale,
                                mandate_version, entry_order_id, must_exit_by,
                                status, pnl_pct, pnl, exit_reason)
            VALUES (cfg.sym, 'buy', 10, v_news, v_dec, 'simulated', 1,
                    cfg.sym||'-order-'||i, current_date, 'closed', cfg.pnl, cfg.pnl*1000,
                    CASE WHEN cfg.pnl < 0 THEN 'stop_loss' ELSE 'take_profit' END)
            RETURNING id INTO v_trade;

            PERFORM apply_trade_outcome(v_trade);
        END LOOP;
    END LOOP;
END $$;
SQL

bad_w=$(psqlv  -c "select effective_weight from source_effective_weight where name='Seeking Alpha';")
good_w=$(psqlv -c "select effective_weight from source_effective_weight where name='SEC EDGAR';")
untouched=$(psqlv -c "select effective_weight from source_effective_weight where name='Reuters';")

equals "a source that keeps losing is demoted"  "$bad_w"  "0.2600"
equals "a source that keeps winning is promoted" "$good_w" "1.3500"
equals "an unused source is left alone"          "$untouched" "0.7500"
equals "every adjustment is journalled" \
    "$(psqlv -c "select count(*) from source_weight_history;")" "12"

first_trade=$(psqlv -c "select min(id) from trades where status='closed';")
equals "re-attributing a counted trade is a no-op" \
    "$(psqlv -c "select coalesce(apply_trade_outcome($first_trade)::text,'skipped');")" "skipped"
equals "and leaves the journal untouched" \
    "$(psqlv -c "select count(*) from source_weight_history where trade_id=$first_trade;")" "1"

echo
if [ "$fail" -eq 0 ]; then
    echo "All schema checks passed."
else
    echo "SCHEMA CHECKS FAILED."
fi
exit "$fail"
