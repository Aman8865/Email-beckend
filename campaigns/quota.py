"""
Per-sender daily send quota helpers backed by Redis.

Key format: `smtp_quota:<sender_id>:<YYYY-MM-DD>` (UTC date).
Value: integer count of successful sends today.
TTL: 48 hours — auto-cleanup; only today's key is ever read.

Counts are advisory: a tight race could let a couple of sends slip past
the limit, but Redis INCR is atomic so we won't double-count.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

import redis
from django.conf import settings

log = logging.getLogger(__name__)

_QUOTA_TTL_SECONDS = 60 * 60 * 48  # 48 hours
_client: redis.Redis | None = None


def _redis() -> redis.Redis:
    global _client
    if _client is None:
        _client = redis.Redis.from_url(
            settings.CELERY_BROKER_URL, decode_responses=True
        )
    return _client


def _today_key(sender_id) -> str:
    today = datetime.now(timezone.utc).strftime('%Y-%m-%d')
    return f'smtp_quota:{sender_id}:{today}'


def get_sent_today(sender_id) -> int:
    """Return how many emails this sender has sent today (UTC). 0 on error."""
    try:
        val = _redis().get(_today_key(sender_id))
        return int(val) if val else 0
    except Exception as exc:
        log.warning('quota get failed for %s: %s', sender_id, exc)
        return 0


def increment(sender_id) -> int:
    """Atomically increment today's counter. Returns the new value."""
    key = _today_key(sender_id)
    try:
        pipe = _redis().pipeline()
        pipe.incr(key, 1)
        pipe.expire(key, _QUOTA_TTL_SECONDS)
        new_val, _ = pipe.execute()
        return int(new_val)
    except Exception as exc:
        log.warning('quota incr failed for %s: %s', sender_id, exc)
        return 0


class QuotaExceeded(Exception):
    """Raised when a sender has hit its daily_limit for today."""

    def __init__(self, sender_id, sent: int, limit: int):
        self.sender_id = sender_id
        self.sent = sent
        self.limit = limit
        super().__init__(
            f'Daily quota exceeded for sender {sender_id}: '
            f'{sent}/{limit} sent today'
        )


def check_and_reserve(sender_id, daily_limit: int) -> int:
    """
    Atomically check quota and reserve a slot. Returns the new count
    after reservation. Raises QuotaExceeded if the limit is already
    reached. Pass daily_limit=0 to disable the check.
    """
    if not daily_limit or daily_limit <= 0:
        return 0
    new_count = increment(sender_id)
    if new_count > daily_limit:
        # Roll back the reservation so the counter reflects actual sends.
        try:
            _redis().decr(_today_key(sender_id), 1)
        except Exception:
            pass
        raise QuotaExceeded(sender_id, new_count - 1, daily_limit)
    return new_count
