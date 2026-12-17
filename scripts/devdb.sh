#!/usr/bin/env bash
# Local development database.
#
#   ./scripts/devdb.sh start    spin it up, apply migrations, print the DSN
#   ./scripts/devdb.sh stop     shut it down
#   ./scripts/devdb.sh reset    drop everything and re-migrate
#   ./scripts/devdb.sh psql     open a shell on it
#
# This is for development only. Production state lives in a managed Postgres;
# the application only ever sees DATABASE_URL, so the two are interchangeable.

set -euo pipefail
export LC_ALL=C LANG=C          # Postgres aborts on macOS without this

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PGROOT="${ANCHORLINE_DEVDB:-${TMPDIR:-/tmp}/anchorline-devdb}"
PGPORT=54410
DB=anchorline

if [ -d /opt/homebrew/opt/postgresql@16/bin ]; then
    export PATH="/opt/homebrew/opt/postgresql@16/bin:$PATH"
fi

DSN="postgresql://postgres@localhost:${PGPORT}/${DB}?host=${PGROOT}"

# One schema path for every database. This used to replay every file with
# psql, which works exactly once and silently diverges from whatever a managed
# Postgres has actually had applied. bootstrap_db.py keeps a ledger, so "has
# 003 been applied here?" has the same answer however the database was made.
migrate() {
    local py="$REPO_ROOT/.venv/bin/python"
    [ -x "$py" ] || py=python3
    "$py" "$REPO_ROOT/scripts/bootstrap_db.py" --dsn "$DSN"
}

case "${1:-start}" in
    start)
        if pg_ctl -D "$PGROOT/data" status >/dev/null 2>&1; then
            echo "already running"
        else
            if [ ! -d "$PGROOT/data" ]; then
                mkdir -p "$PGROOT"
                initdb -D "$PGROOT/data" -U postgres --auth=trust -E UTF8 --locale=C >/dev/null
                echo "initialised cluster at $PGROOT"
            fi
            pg_ctl -D "$PGROOT/data" \
                   -o "-p $PGPORT -k $PGROOT -c listen_addresses=''" \
                   -l "$PGROOT/log" start >/dev/null
            sleep 2
            echo "started"
        fi
        if ! psql -h "$PGROOT" -p "$PGPORT" -U postgres -lqt | cut -d'|' -f1 | grep -qw "$DB"; then
            createdb -h "$PGROOT" -p "$PGPORT" -U postgres "$DB"
            echo "created database $DB"
            migrate
        fi
        echo
        echo "DATABASE_URL=$DSN"
        ;;
    stop)
        pg_ctl -D "$PGROOT/data" stop -m fast >/dev/null 2>&1 && echo "stopped" || echo "not running"
        ;;
    reset)
        dropdb -h "$PGROOT" -p "$PGPORT" -U postgres --if-exists "$DB"
        createdb -h "$PGROOT" -p "$PGPORT" -U postgres "$DB"
        echo "recreated $DB"
        migrate
        ;;
    psql)
        shift || true
        exec psql -h "$PGROOT" -p "$PGPORT" -U postgres -d "$DB" "$@"
        ;;
    dsn)
        echo "$DSN"
        ;;
    *)
        echo "usage: $0 {start|stop|reset|psql|dsn}" >&2
        exit 2
        ;;
esac
