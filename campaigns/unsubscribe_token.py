"""
Stateless tokens for the per-recipient unsubscribe URL.

Each token is a Fernet-encrypted, URL-safe blob carrying the recipient
email and originating campaign id. Verification returns the decoded
payload — no database lookup needed.

No-auth backend: the token does NOT carry a user_id since there are no
tenants. Reuses the FIRNET_KEY used by `sender_crypto.py`.

Usage at send time:
    token = generate_unsubscribe_token(email, campaign_id)
    url   = f'{settings.UNSUBSCRIBE_BASE_URL}/unsubscribe/{token}/'

Usage at click time:
    payload = verify_unsubscribe_token(token)
    if payload:
        email = payload['email']; campaign_id = payload['campaign_id']; ...
"""
import json
import logging
import time

from cryptography.fernet import InvalidToken

from .sender_crypto import _get_fernet

logger = logging.getLogger(__name__)


def generate_unsubscribe_token(email, campaign_id=''):
    """Build an opaque, signed token. Returns a URL-safe ASCII string."""
    payload = {
        'e':  (email or '').strip().lower(),
        'c':  str(campaign_id or ''),
        'ts': int(time.time()),
    }
    raw = json.dumps(payload, separators=(',', ':')).encode('utf-8')
    f = _get_fernet()
    return f.encrypt(raw).decode('ascii')


def verify_unsubscribe_token(token):
    """
    Decode a token. Returns dict {'email', 'campaign_id', 'issued_at'}
    on success, or None if the token is invalid / tampered / unreadable.

    No TTL enforced: an unsubscribe link from any old campaign should still
    let the recipient opt out.
    """
    if not token:
        return None
    f = _get_fernet()
    try:
        raw = f.decrypt(token.encode('ascii') if isinstance(token, str) else token)
    except InvalidToken:
        return None
    except Exception as e:
        logger.warning('verify_unsubscribe_token: decrypt failed: %s', e)
        return None

    try:
        payload = json.loads(raw.decode('utf-8'))
    except (ValueError, UnicodeDecodeError) as e:
        logger.warning('verify_unsubscribe_token: payload parse failed: %s', e)
        return None

    out = {
        'email':       payload.get('e', ''),
        'campaign_id': payload.get('c', ''),
        'issued_at':   int(payload.get('ts', 0) or 0),
    }
    if not out['email']:
        return None
    return out
