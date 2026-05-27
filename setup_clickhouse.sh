#!/bin/bash
# Run ClickHouse migrations against the no-auth backend's clickhouse-email-noauth container.
# Reads CLICKHOUSE_USER + CLICKHOUSE_PASSWORD from .env

set -e
cd "$(dirname "$0")"

# Load env
if [ -f .env ]; then
    set -a
    # shellcheck disable=SC1091
    source .env
    set +a
fi

CH_USER="${CLICKHOUSE_USER:-email_noauth_user}"
CH_PASS="${CLICKHOUSE_PASSWORD:-email_noauth_pass}"
CH_CONTAINER="clickhouse-email-noauth"
SQL_FILE="campaigns/migrations_clickhouse.sql"

echo "[setup] Running migrations from $SQL_FILE on container '$CH_CONTAINER'..."

# Wait until ClickHouse is healthy (max 30s)
for i in $(seq 1 30); do
    if docker exec "$CH_CONTAINER" clickhouse-client --user "$CH_USER" --password "$CH_PASS" --query "SELECT 1" > /dev/null 2>&1; then
        break
    fi
    echo "  waiting for ClickHouse... ($i/30)"
    sleep 1
done

# Pipe the SQL file into clickhouse-client via the container's stdin (--multiquery splits on ';')
docker exec -i "$CH_CONTAINER" clickhouse-client \
    --user "$CH_USER" \
    --password "$CH_PASS" \
    --multiquery < "$SQL_FILE"

echo "[setup] Migrations applied. Tables in email_noauth_db:"
docker exec "$CH_CONTAINER" clickhouse-client --user "$CH_USER" --password "$CH_PASS" --database email_noauth_db --query "SHOW TABLES"
