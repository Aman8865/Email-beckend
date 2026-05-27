"""
Recipient resolution helpers for email campaigns.

Pre-Celery, this module also held a synchronous `send_campaign_now()` flow.
That has been replaced by the Celery task chain in `campaigns.tasks`.
The helpers here remain — they're called from the task layer to parse
recipients out of either `manual_entry` (comma/newline separated emails) or
`csv_data` (parsed CSV/Excel JSON: `{"headers": [...], "rows": [...]}`).
"""
import re


# Simple email regex for parsing manual_entry
EMAIL_RE = re.compile(r'[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}')


def user_friendly_smtp_error(msg):
    """Turn an SMTP error message into a short, user-friendly line."""
    s = (msg or '').strip()
    if not s:
        return 'Email service error. Try again later.'
    if '451' in s or '450' in s or 'temporarily unavailable' in s.lower():
        return 'Email service temporarily unavailable. Please try again in a few minutes.'
    if '550' in s and ('authentication required' in s.lower() or 'sender' in s.lower()):
        return 'Sender address must be verified in Brevo. Add your From address in Brevo under Senders & Domains.'
    if '550' in s or '553' in s or 'reject' in s.lower():
        return 'Recipient or sender rejected by email server. Check addresses and try again.'
    if '421' in s or 'connection' in s.lower():
        return 'Could not reach email service. Check network and try again.'
    if len(s) > 120:
        return s[:117] + '...'
    return s


def parse_emails_from_manual_entry(manual_entry):
    """Parse manual_entry (newline/comma separated) into (valid, invalid) email lists.

    Each part of the input is classified as valid or invalid:
      - Exact regex match → valid.
      - No exact match but findall yields embedded emails → those go to valid
        (preserves prior behaviour of pulling clean emails out of noisy parts).
      - Neither → the original part is captured as invalid so the UI can show it.
    Both lists are deduped (order preserved).
    """
    if not manual_entry or not str(manual_entry).strip():
        return [], []
    text = str(manual_entry).strip()
    parts = re.split(r'[\n,\s]+', text)
    valid = []
    invalid = []
    for part in parts:
        part = part.strip()
        if not part:
            continue
        if EMAIL_RE.fullmatch(part):
            valid.append(part)
            continue
        embedded = EMAIL_RE.findall(part)
        if embedded:
            valid.extend(embedded)
        else:
            invalid.append(part)
    return list(dict.fromkeys(valid)), list(dict.fromkeys(invalid))


def _norm(s):
    """Normalize a header for case-insensitive matching."""
    return re.sub(r'[^a-z0-9]', '', str(s or '').lower())


def parse_recipients_from_csv_data(csv_data):
    """
    Extract recipients from parsed CSV/Excel data.
    Expected shape: {"headers": [...], "rows": [{col: val, ...}, ...]}
    Returns (valid_recipients, invalid_emails):
      - valid_recipients: list of {"email": "...", "first_name": "...", "last_name": "...", ...}
      - invalid_emails: list of raw email strings whose value was present but not a
        valid format. Empty cells / missing email column are skipped (not invalid).
    Both are deduped; order preserved.
    """
    # csv_data may arrive as a JSON string (from ClickHouse String column) or dict
    import json
    if isinstance(csv_data, str):
        if not csv_data.strip():
            return [], []
        try:
            csv_data = json.loads(csv_data)
        except Exception:
            return [], []

    if not csv_data or not isinstance(csv_data, dict):
        return [], []
    rows = csv_data.get('rows') or []
    if not rows:
        return [], []

    # Find email column (case/space-insensitive)
    headers = csv_data.get('headers') or (list(rows[0].keys()) if rows else [])
    email_col = None
    first_name_col = None
    last_name_col = None
    for h in headers:
        n = _norm(h)
        if email_col is None and n in ('email', 'emailaddress', 'mail', 'emailid'):
            email_col = h
        elif first_name_col is None and n in ('firstname', 'fname', 'name', 'first'):
            first_name_col = h
        elif last_name_col is None and n in ('lastname', 'lname', 'last', 'surname'):
            last_name_col = h

    if not email_col:
        return [], []

    recipients = []
    seen_valid = set()
    invalid = []
    seen_invalid = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        raw_email = str(row.get(email_col, '') or '').strip()
        if not raw_email:
            # Empty cell — silently skip, not "invalid".
            continue
        if not EMAIL_RE.fullmatch(raw_email):
            if raw_email not in seen_invalid:
                seen_invalid.add(raw_email)
                invalid.append(raw_email)
            continue
        if raw_email in seen_valid:
            continue
        seen_valid.add(raw_email)
        recipients.append({
            'email': raw_email,
            'first_name': str(row.get(first_name_col, '') or '').strip() if first_name_col else '',
            'last_name': str(row.get(last_name_col, '') or '').strip() if last_name_col else '',
            '_row': row,
        })
    return recipients, invalid
