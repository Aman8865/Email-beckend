"""
ClickHouse Database Connection Manager for Email Campaign Service.

Thread-safe per-thread Client (clickhouse_driver) with lazy connect + retry.
Pattern adapted from RCS/omni_rcs/clickhouse_db.py — but reads its own
CLICKHOUSE_* settings, points at the dedicated email_db container (port 9001).

Usage:
    from campaigns.clickhouse_db import ch_db
    rows = ch_db.execute("SELECT * FROM email_campaigns WHERE id = %(id)s", {'id': uid})
    ch_db.execute("INSERT INTO email_messageout (...) VALUES", [(...), (...)])
"""
import logging
import threading
import time
from clickhouse_driver import Client
from clickhouse_driver.errors import NetworkError, SocketTimeoutError
from django.conf import settings

logger = logging.getLogger(__name__)


class ClickHouseEmailDB:
    """Thread-safe ClickHouse client manager for the email service.

    Each thread gets its own Client (lazy-created on first use). Reconnects
    automatically on transient network errors.
    """

    def __init__(self):
        self._local = threading.local()

    # ------------------------------------------------------------------ private

    def _build_client(self):
        return Client(
            host=settings.CLICKHOUSE_HOST,
            port=settings.CLICKHOUSE_PORT,
            user=settings.CLICKHOUSE_USER,
            password=settings.CLICKHOUSE_PASSWORD,
            database=settings.CLICKHOUSE_DB,
            settings={
                'use_numpy': False,
                'date_time_input_format': 'best_effort',
            },
            connect_timeout=10,
            send_receive_timeout=300,
        )

    def _get_client(self):
        """Get or create per-thread client."""
        client = getattr(self._local, 'client', None)
        if client is None:
            client = self._build_client()
            self._local.client = client
        return client

    def _drop_client(self):
        client = getattr(self._local, 'client', None)
        if client is not None:
            try:
                client.disconnect()
            except Exception:
                pass
        self._local.client = None

    # ------------------------------------------------------------------ public

    def execute(self, query, params=None, retries=2):
        """
        Run a query (DDL, DML, or SELECT).

        - For SELECT: returns list of tuples.
        - For INSERT: pass params as list of tuples or list of dicts.
            ch_db.execute("INSERT INTO t (a,b) VALUES", [(1,'x'), (2,'y')])
        """
        last_error = None
        for attempt in range(retries + 1):
            try:
                client = self._get_client()
                return client.execute(query, params) if params is not None else client.execute(query)
            except (NetworkError, SocketTimeoutError, BrokenPipeError) as e:
                last_error = e
                logger.warning('ClickHouse network error (attempt %d/%d): %s', attempt + 1, retries + 1, e)
                self._drop_client()
                if attempt < retries:
                    time.sleep(0.5 * (attempt + 1))
                    continue
                raise
            except Exception as e:
                logger.exception('ClickHouse query failed: %s', query[:200])
                raise
        if last_error:
            raise last_error

    def execute_with_columns(self, query, params=None):
        """Run SELECT and return (rows, column_names) tuple."""
        client = self._get_client()
        result = client.execute(query, params, with_column_types=True) if params is not None \
            else client.execute(query, with_column_types=True)
        rows, col_types = result
        col_names = [c[0] for c in col_types]
        return rows, col_names

    def select_dicts(self, query, params=None):
        """Run SELECT and return list of dicts (column_name -> value)."""
        rows, cols = self.execute_with_columns(query, params)
        return [dict(zip(cols, row)) for row in rows]

    def insert(self, table, rows):
        """Bulk insert. `rows` is a list of dicts.

            ch_db.insert('email_messageout', [
                {'campaign_id': uid, 'recipient_email': 'a@b.com', ...},
                ...
            ])
        """
        if not rows:
            return 0
        cols = list(rows[0].keys())
        col_str = ', '.join(cols)
        query = f'INSERT INTO {table} ({col_str}) VALUES'
        return self.execute(query, rows)

    def ping(self):
        """Health check."""
        try:
            return self.execute('SELECT 1')[0][0] == 1
        except Exception:
            return False


# Global singleton — import this everywhere
ch_db = ClickHouseEmailDB()
