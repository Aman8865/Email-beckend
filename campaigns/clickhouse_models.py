"""
ClickHouse-backed model wrappers for Email Campaign Service.

These are NOT Django models — they are class-method-only wrappers around
the `ch_db` connection. Each class corresponds to one ClickHouse table.

Usage:
    from campaigns.clickhouse_models import EmailCampaignCH, EmailMessageOutCH

    c = EmailCampaignCH.create({'campaign_name': 'X', 'subject': 'Hi', ...})
    EmailCampaignCH.update(c['id'], {'status': 'sent'})
    rows = EmailCampaignCH.list(filters={'status': 'complete'}, limit=50)

    EmailMessageOutCH.bulk_insert([{'campaign_id': c['id'], 'recipient_email': '...', ...}, ...])
"""
import uuid
from datetime import datetime, timezone
from .clickhouse_db import ch_db


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _now_utc():
    """Current UTC datetime — ClickHouse stores as DateTime64(3, 'UTC')."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _coerce_uuid(value):
    """Accept str or UUID, return UUID."""
    if isinstance(value, uuid.UUID):
        return value
    return uuid.UUID(str(value))


def _row_to_dict(row, col_names):
    """Convert a ClickHouse result row to a dict, normalizing UUIDs to strings."""
    out = {}
    for col, val in zip(col_names, row):
        if isinstance(val, uuid.UUID):
            out[col] = str(val)
        elif isinstance(val, datetime):
            # Always serialize as ISO 8601 UTC string for JSON compatibility
            out[col] = val.replace(tzinfo=timezone.utc).isoformat() if val.tzinfo is None else val.isoformat()
        else:
            out[col] = val
    return out


# ===========================================================================
# EmailCampaignCH — wrapper around email_db.email_campaigns
# Engine: ReplacingMergeTree(version) — updates increment `version`
# ===========================================================================

class EmailCampaignCH:
    """CRUD wrapper for the email_campaigns table."""

    TABLE = 'email_campaigns'

    DEFAULT_FIELDS = {
        'campaign_name': '',
        'subject': '',
        'template_id': 0,
        'from_name': '',
        'from_email': '',
        'reply_to': '',
        'sender_id': '',
        'schedule_type': 'immediate',
        'scheduled_at': None,
        'status': 'draft',
        'owner_id': 0,
        'user_id': uuid.UUID('00000000-0000-0000-0000-000000000000'),
        'email_count': 0,
    }

    @classmethod
    def _normalize(cls, data):
        """Apply defaults to known fields only."""
        row = dict(cls.DEFAULT_FIELDS)
        for k, v in (data or {}).items():
            if k in row or k in ('campaign_id', 'created_at', 'updated_at', 'version'):
                row[k] = v
        return row

    @classmethod
    def create(cls, data):
        """Insert a new campaign. Returns the created row as a dict."""
        row = cls._normalize(data)
        new_id = uuid.uuid4()
        now = _now_utc()
        row['campaign_id'] = new_id
        row['created_at'] = now
        row['updated_at'] = now
        row['version'] = 1
        print(f'[CREATE] row before insert: user_id={row.get("user_id")!r} owner_id={row.get("owner_id")!r}', flush=True)
        ch_db.insert(cls.TABLE, [row])
        return cls.get(new_id)

    @classmethod
    def get(cls, campaign_id):
        """Fetch a single campaign by campaign_id (FINAL for ReplacingMergeTree consistency)."""
        cid = _coerce_uuid(campaign_id)
        rows, cols = ch_db.execute_with_columns(
            f'SELECT * FROM {cls.TABLE} FINAL WHERE campaign_id = %(cid)s LIMIT 1',
            {'cid': cid},
        )
        if not rows:
            return None
        out = _row_to_dict(rows[0], cols)
        # Frontend convenience: expose campaign_id also as 'id' (legacy alias)
        out['id'] = out.get('campaign_id')
        return out

    @classmethod
    def update(cls, campaign_id, updates):
        """Update by inserting a new row with version+1. ReplacingMergeTree merges later."""
        existing = cls.get(campaign_id)
        if not existing:
            return None

        def _to_dt(val):
            if val is None or isinstance(val, datetime):
                return val.replace(tzinfo=None) if isinstance(val, datetime) and val.tzinfo else val
            if isinstance(val, str) and val.strip():
                try:
                    dt = datetime.fromisoformat(val.replace('Z', '+00:00'))
                    return dt.replace(tzinfo=None) if dt.tzinfo else dt
                except (ValueError, AttributeError):
                    return None
            return None

        merged = dict(existing)
        merged.update(updates or {})
        # Drop any 'id' alias that may have come back from get()
        merged.pop('id', None)

        for dt_field in ('created_at', 'updated_at', 'scheduled_at'):
            if dt_field in merged:
                merged[dt_field] = _to_dt(merged[dt_field])

        merged['campaign_id'] = _coerce_uuid(existing['campaign_id'])
        merged['updated_at'] = _now_utc()
        merged['version'] = (existing.get('version') or 1) + 1

        merged = cls._normalize(merged)
        merged['campaign_id'] = _coerce_uuid(existing['campaign_id'])
        merged['updated_at'] = _now_utc()
        merged['version'] = (existing.get('version') or 1) + 1
        for dt_field in ('created_at', 'scheduled_at'):
            merged[dt_field] = _to_dt(merged.get(dt_field))

        # ClickHouse driver writes Python strings into UUID columns as zeros.
        # Coerce explicitly so the user_id survives ReplacingMergeTree versions.
        if isinstance(merged.get('user_id'), str):
            try:
                merged['user_id'] = uuid.UUID(merged['user_id'])
            except (ValueError, TypeError):
                merged['user_id'] = uuid.UUID('00000000-0000-0000-0000-000000000000')

        ch_db.insert(cls.TABLE, [merged])
        return cls.get(campaign_id)

    @classmethod
    def list(cls, filters=None, limit=100, offset=0, order_by='created_at DESC'):
        """List campaigns with optional filters (dict of column=value)."""
        where_parts = ["status != 'deleted'"]
        params = {}
        for k, v in (filters or {}).items():
            where_parts.append(f'{k} = %({k})s')
            params[k] = v
        where = ' AND '.join(where_parts) if where_parts else '1=1'
        params['limit'] = int(limit)
        params['offset'] = int(offset)
        query = f'SELECT * FROM {cls.TABLE} FINAL WHERE {where} ORDER BY {order_by} LIMIT %(limit)s OFFSET %(offset)s'
        rows, cols = ch_db.execute_with_columns(query, params)
        out = [_row_to_dict(r, cols) for r in rows]
        # Expose campaign_id also as 'id' (frontend uses 'id' in keys/state)
        for r in out:
            r['id'] = r.get('campaign_id')
        return out

    @classmethod
    def count(cls, filters=None):
        where_parts = ["status != 'deleted'"]
        params = {}
        for k, v in (filters or {}).items():
            where_parts.append(f'{k} = %({k})s')
            params[k] = v
        where = ' AND '.join(where_parts)
        rows = ch_db.execute(f'SELECT count() FROM {cls.TABLE} FINAL WHERE {where}', params)
        return rows[0][0] if rows else 0

    @classmethod
    def delete(cls, campaign_id):
        """Soft delete — set status='deleted' (ReplacingMergeTree update)."""
        return cls.update(campaign_id, {'status': 'deleted'})

    @classmethod
    def find_scheduled_due(cls):
        """Return scheduled campaigns whose scheduled_at <= now('UTC')."""
        rows, cols = ch_db.execute_with_columns(
            f"""SELECT * FROM {cls.TABLE} FINAL
                WHERE status = 'scheduled'
                  AND scheduled_at IS NOT NULL
                  AND scheduled_at <= now('UTC')
                ORDER BY scheduled_at ASC
                LIMIT 100"""
        )
        out = [_row_to_dict(r, cols) for r in rows]
        for r in out:
            r['id'] = r.get('campaign_id')
        return out


# ===========================================================================
# EmailMessageOutCH — wrapper around email_db.email_messageout
# Engine: MergeTree partitioned by toYYYYMM(created_at)
# Append-only — for status updates we INSERT a new row with same id (NOT supported on MergeTree)
# So we use ALTER TABLE UPDATE for in-place updates.
# ===========================================================================

class EmailMessageOutCH:
    """Per-recipient send log."""

    TABLE = 'email_messageout'

    @classmethod
    def bulk_insert(cls, rows):
        """Insert N recipient queue rows. `rows` = list of dicts.
        (Legacy method kept for backward compatibility — new flow uses insert_send_result.)
        """
        if not rows:
            return 0
        normalized = []
        now = _now_utc()
        for r in rows:
            row = {
                'campaign_id': _coerce_uuid(r['campaign_id']),
                'recipient_email': r['recipient_email'],
                'subject': r.get('subject', r.get('subject_rendered', '')),
                'body_html': r.get('body_html', ''),
                'from_email': r.get('from_email', ''),
                'from_name': r.get('from_name', ''),
                'status': r.get('status', 'queued'),
                'error_message': '',
                'created_at': now,
                'sent_at': None,
            }
            normalized.append(row)
        ch_db.insert(cls.TABLE, normalized)
        return len(normalized)

    @classmethod
    def update_status(cls, campaign_id, recipient_email, status, error_message=''):
        """Update by composite key (campaign_id, recipient_email). Synchronous mutation."""
        params = {
            'cid': _coerce_uuid(campaign_id),
            'email': recipient_email,
            'status': status,
            'error_message': error_message or '',
        }
        sent_at_set = ", sent_at = now64(3, 'UTC')" if status in ('sent',) else ''
        query = f"""ALTER TABLE {cls.TABLE} UPDATE
                    status = %(status)s,
                    error_message = %(error_message)s
                    {sent_at_set}
                  WHERE campaign_id = %(cid)s AND recipient_email = %(email)s
                  SETTINGS mutations_sync = 2"""
        ch_db.execute(query, params)

    @classmethod
    def list_by_campaign(cls, campaign_id, limit=1000):
        cid = _coerce_uuid(campaign_id)
        rows, cols = ch_db.execute_with_columns(
            f'SELECT * FROM {cls.TABLE} WHERE campaign_id = %(cid)s ORDER BY created_at DESC LIMIT %(limit)s',
            {'cid': cid, 'limit': int(limit)},
        )
        return [_row_to_dict(r, cols) for r in rows]

    @classmethod
    def list_paginated_by_campaign(cls, campaign_id, page=1, page_size=50):
        """Return (rows, total) for the delivery report UI. Newest first."""
        cid = _coerce_uuid(campaign_id)
        page = max(int(page), 1)
        page_size = max(int(page_size), 1)
        offset = (page - 1) * page_size
        rows, cols = ch_db.execute_with_columns(
            f"""SELECT recipient_email, subject, from_email, from_name,
                       status, error_message, created_at, sent_at
                FROM {cls.TABLE}
                WHERE campaign_id = %(cid)s
                ORDER BY created_at DESC
                LIMIT %(limit)s OFFSET %(offset)s""",
            {'cid': cid, 'limit': page_size, 'offset': offset},
        )
        data = [_row_to_dict(r, cols) for r in rows]
        total_rows = ch_db.execute(
            f'SELECT count() FROM {cls.TABLE} WHERE campaign_id = %(cid)s',
            {'cid': cid},
        )
        total = int(total_rows[0][0]) if total_rows else 0
        return data, total

    @classmethod
    def stats_by_campaign(cls, campaign_id):
        """Return aggregate counts: queued, sent, failed, bounced."""
        cid = _coerce_uuid(campaign_id)
        rows = ch_db.execute(
            f"""SELECT status, count() AS n FROM {cls.TABLE}
                WHERE campaign_id = %(cid)s GROUP BY status""",
            {'cid': cid},
        )
        out = {'queued': 0, 'sent': 0, 'failed': 0, 'bounced': 0, 'retrying': 0, 'skipped': 0}
        for status, n in rows:
            out[status] = n
        out['total'] = sum(out.values())
        return out

    @classmethod
    def stats_by_owner(cls, owner_id=None):
        """Return aggregate counts across all campaigns for a given owner.

        Joins on EmailCampaignCH to scope by owner. When owner_id is None,
        aggregates across the entire system (admin view).
        """
        params = {}
        # Subquery: which campaign_ids belong to this owner?
        if owner_id is not None:
            scope = "WHERE m.campaign_id IN (SELECT campaign_id FROM email_campaigns FINAL WHERE owner_id = %(owner)s)"
            params['owner'] = int(owner_id)
        else:
            scope = ""
        rows = ch_db.execute(
            f"""SELECT m.status, count() AS n
                FROM {cls.TABLE} m
                {scope}
                GROUP BY m.status""",
            params,
        )
        out = {'queued': 0, 'sent': 0, 'failed': 0, 'bounced': 0, 'retrying': 0, 'skipped': 0}
        for status, n in rows:
            out[status] = n
        out['total'] = sum(out.values())
        return out

    @classmethod
    def insert_send_result(cls, row):
        """Single-row INSERT of a finalized send result.

        Used by the new flow: when a recipient send finishes (SENT or FAILED),
        we record it here as the historical archive. messagein row is then
        deleted.

        Required keys: campaign_id, recipient_email, status
        Optional: subject, body_html, from_email, from_name,
                  error_message, sent_at (auto-set if status='sent' and not provided)
        """
        now = _now_utc()
        status = row.get('status', 'sent')
        sent_at = row.get('sent_at')
        if status == 'sent' and sent_at is None:
            sent_at = now
        record = {
            'campaign_id': _coerce_uuid(row['campaign_id']),
            'recipient_email': row['recipient_email'],
            'subject': row.get('subject', row.get('subject_rendered', '')),
            'body_html': row.get('body_html', ''),
            'from_email': row.get('from_email', ''),
            'from_name': row.get('from_name', ''),
            'status': status,
            'error_message': row.get('error_message', ''),
            'created_at': row.get('created_at') or row.get('queued_at') or now,
            'sent_at': sent_at,
        }
        ch_db.insert(cls.TABLE, [record])


# ===========================================================================
# EmailMessageInCH — wrapper around email_db.email_messagein
#
# Live PENDING queue for outbound recipients. Worker reads these, sends,
# then deletes the row.
# ===========================================================================

class EmailMessageInCH:
    """Live PENDING queue for outbound recipients."""

    TABLE = 'email_messagein'

    @classmethod
    def bulk_insert_recipients(cls, rows):
        """Insert N recipient rows with status='PENDING'.

        Required per row: campaign_id, recipient_email
        Optional per row: subject, body_html, from_email, from_name
        """
        if not rows:
            return 0
        now = _now_utc()
        normalized = []
        for r in rows:
            normalized.append({
                'campaign_id': _coerce_uuid(r['campaign_id']),
                'recipient_email': r['recipient_email'],
                'subject': r.get('subject', r.get('subject_rendered', '')),
                'body_html': r.get('body_html', ''),
                'from_email': r.get('from_email', ''),
                'from_name': r.get('from_name', ''),
                'status': 'PENDING',
                'retry_count': 0,
                'created_at': now,
            })
        ch_db.insert(cls.TABLE, normalized)
        return len(normalized)

    @classmethod
    def list_pending_by_campaign(cls, campaign_id, limit=10000):
        """Return all PENDING rows for a campaign (queue rows only).
        Identifier per row = (campaign_id, recipient_email). No separate id.
        """
        cid = _coerce_uuid(campaign_id)
        rows, cols = ch_db.execute_with_columns(
            f"""SELECT campaign_id, recipient_email,
                       subject, body_html, from_email, from_name, retry_count
                FROM {cls.TABLE}
                WHERE campaign_id = %(cid)s AND status = 'PENDING'
                ORDER BY created_at ASC
                LIMIT %(limit)s""",
            {'cid': cid, 'limit': int(limit)},
        )
        return [_row_to_dict(r, cols) for r in rows]

    @classmethod
    def count_pending_by_campaign(cls, campaign_id):
        """Count of rows still PENDING/PROCESSING/RETRYING for a campaign."""
        cid = _coerce_uuid(campaign_id)
        result = ch_db.execute(
            f"""SELECT count() FROM {cls.TABLE}
                WHERE campaign_id = %(cid)s
                  AND status IN ('PENDING', 'PROCESSING', 'RETRYING')""",
            {'cid': cid},
        )
        return result[0][0] if result else 0

    @classmethod
    def mark_processing(cls, campaign_id, recipient_email):
        """Atomic-ish UPDATE to status='PROCESSING' by (campaign_id, recipient_email)."""
        ch_db.execute(
            f"""ALTER TABLE {cls.TABLE} UPDATE status = 'PROCESSING'
                WHERE campaign_id = %(cid)s AND recipient_email = %(email)s
                SETTINGS mutations_sync = 2""",
            {'cid': _coerce_uuid(campaign_id), 'email': recipient_email},
        )

    @classmethod
    def mark_retrying(cls, campaign_id, recipient_email, retry_count):
        """Increment retry_count and flip status to RETRYING."""
        ch_db.execute(
            f"""ALTER TABLE {cls.TABLE}
                UPDATE status = 'RETRYING', retry_count = %(retry_count)s
                WHERE campaign_id = %(cid)s AND recipient_email = %(email)s
                SETTINGS mutations_sync = 2""",
            {'cid': _coerce_uuid(campaign_id), 'email': recipient_email,
             'retry_count': int(retry_count)},
        )

    @classmethod
    def delete_recipient(cls, campaign_id, recipient_email):
        """Hard-delete the queue row for (campaign_id, recipient_email).
        Used after the result has been written into email_messageout.
        """
        ch_db.execute(
            f"""ALTER TABLE {cls.TABLE} DELETE
                WHERE campaign_id = %(cid)s AND recipient_email = %(email)s
                SETTINGS mutations_sync = 2""",
            {'cid': _coerce_uuid(campaign_id), 'email': recipient_email},
        )

    # Back-compat alias (some old call sites may still call delete_by_id)
    delete_by_id = delete_recipient
