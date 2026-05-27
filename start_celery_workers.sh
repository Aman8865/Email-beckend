#!/bin/bash
# Start Celery worker (autoscale 2-20) + Beat scheduler for the Email Campaign Service.
# Mirrors RCS pattern but uses email-specific queues, app, broker, PIDs, and log files.
#
# Usage:  bash start_celery_workers.sh
# Stop:   bash stop_celery_workers.sh

set -e
cd "$(dirname "$0")"

# Resolve celery binary via venv (no need to activate)
CELERY_BIN="$PWD/.venv/bin/celery"
if [ ! -x "$CELERY_BIN" ]; then
    echo "[error] $CELERY_BIN not found. Run 'uv sync' first." >&2
    exit 1
fi
export PATH="$PWD/.venv/bin:$PATH"

# Sanity-check infra is up before starting workers
echo "[start] Checking infrastructure..."
if ! docker ps --format '{{.Names}}' | grep -q '^clickhouse-email-noauth$'; then
    echo "[error] clickhouse-email-noauth container is not running." >&2
    echo "        Start it with: docker compose -f docker-compose.infra.yml up -d" >&2
    exit 1
fi
if ! docker ps --format '{{.Names}}' | grep -q '^redis-email-noauth$'; then
    echo "[error] redis-email-noauth container is not running." >&2
    echo "        Start it with: docker compose -f docker-compose.infra.yml up -d" >&2
    exit 1
fi
echo "[start] Infra OK. Starting Celery..."

# Stop any existing workers
if [ -f celery_email_worker.pid ]; then
    echo "[start] Existing worker PID file found — stopping first."
    bash stop_celery_workers.sh || true
fi

# Worker — threads pool with 20 concurrency (Python 3.13 compat).
# Note: --autoscale doesn't work with --pool=threads (Celery limitation:
# only prefork pool can grow/shrink workers at runtime). For SMTP I/O-bound
# work, fixed 20 threads is fine — idle threads consume negligible resources.
"$CELERY_BIN" -A email_backend worker \
    --loglevel=info \
    --pool=threads \
    --concurrency=20 \
    --queues=email_send,email_scheduler \
    -n email_worker@%h \
    --pidfile=celery_email_worker.pid \
    --logfile=celery_email_worker.log \
    --detach

# Beat scheduler — periodic tasks (process_scheduled_campaigns every 30s)
"$CELERY_BIN" -A email_backend beat \
    --loglevel=info \
    --pidfile=celery_email_beat.pid \
    --logfile=celery_email_beat.log \
    --detach

sleep 2
echo ""
echo "============================================================"
echo "  Email Campaign — Celery started"
echo "============================================================"
echo "  Worker (autoscale 2-20):"
echo "    PID file : celery_email_worker.pid"
echo "    Log file : celery_email_worker.log"
echo ""
echo "  Beat (scheduler):"
echo "    PID file : celery_email_beat.pid"
echo "    Log file : celery_email_beat.log"
echo ""
echo "  Tail logs:    tail -f celery_email_worker.log"
echo "  Stop:         bash stop_celery_workers.sh"
echo "============================================================"
