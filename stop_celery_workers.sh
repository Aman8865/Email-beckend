#!/bin/bash
# Stop Celery worker + beat for the Email Campaign Service.

cd "$(dirname "$0")"

stop_by_pidfile() {
    local pidfile="$1"
    local label="$2"
    if [ ! -f "$pidfile" ]; then
        echo "[stop] $label: no PID file ($pidfile)"
        return 0
    fi
    local pid
    pid=$(cat "$pidfile" 2>/dev/null || echo "")
    if [ -z "$pid" ]; then
        rm -f "$pidfile"
        echo "[stop] $label: PID file empty, removed"
        return 0
    fi
    if kill -0 "$pid" 2>/dev/null; then
        kill "$pid" 2>/dev/null && echo "[stop] $label: TERM sent to PID $pid"
        # Wait up to 15s for graceful shutdown
        for i in $(seq 1 15); do
            if ! kill -0 "$pid" 2>/dev/null; then
                rm -f "$pidfile"
                echo "[stop] $label: stopped"
                return 0
            fi
            sleep 1
        done
        kill -9 "$pid" 2>/dev/null && echo "[stop] $label: KILL sent to PID $pid"
    else
        echo "[stop] $label: PID $pid not running (stale PID file)"
    fi
    rm -f "$pidfile"
}

stop_by_pidfile "celery_email_worker.pid" "Worker"
stop_by_pidfile "celery_email_beat.pid"   "Beat"

echo "[stop] Done"
