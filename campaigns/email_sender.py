"""
Send campaign emails. Two modes:

  1. Default (`sender_config=None`)  — uses the env-level SMTP backend
     configured in settings (EMAIL_HOST/USER/PASSWORD). This is the
     historical Brevo-only path; remains the fallback.

  2. Per-sender (`sender_config=dict`) — opens a fresh SMTP connection
     using the user's own credentials. The dict must contain:
        host, port, username, password, use_tls (bool, optional → True)
     The user's password arrives already decrypted (`tasks.py` decrypts
     it before calling here).
"""
import re
import traceback
from email.utils import formataddr
from django.core.mail import EmailMultiAlternatives, get_connection
from django.conf import settings


def _clean_display_name(name):
    """Strip characters that break RFC 5322 address parsing.

    Commas, semicolons, and angle brackets in a display name are the
    canonical way to corrupt the From header — Django's mail backend
    treats them as address-list separators and raises "empty element
    in address-list". Also drop newlines (header-injection) and
    leading/trailing whitespace.
    """
    if not name:
        return ''
    cleaned = re.sub(r'[,;<>\r\n"]', ' ', str(name)).strip()
    cleaned = re.sub(r'\s+', ' ', cleaned)
    return cleaned


def _mask(value, head=4, tail=4):
    if not value:
        return '<empty>'
    s = str(value)
    if len(s) <= head + tail:
        return '*' * len(s)
    return f'{s[:head]}...{s[-tail:]} (len={len(s)})'


def _append_unsubscribe_footer(html, unsubscribe_url):
    """Inject a small footer with the unsubscribe link if the template
    doesn't already include one. Email-safe table layout, inline styles.
    Skips injection when the designer mentioned 'unsubscribe' anywhere
    in the HTML — they presumably wired it up via {{unsubscribe_link}}.
    """
    if not unsubscribe_url:
        return html
    haystack = (html or '').lower()
    if 'unsubscribe' in haystack:
        return html
    footer = (
        '<table role="presentation" width="100%" border="0" cellpadding="0" '
        'cellspacing="0" style="margin-top:24px;border-top:1px solid #e5e7eb;">'
        '<tr><td align="center" style="padding:16px;font-family:Arial,sans-serif;'
        'font-size:12px;color:#6b7280;line-height:1.5;">'
        "You're receiving this email because you opted in.<br/>"
        f'<a href="{unsubscribe_url}" style="color:#6b7280;text-decoration:underline;">'
        'Unsubscribe</a>'
        '</td></tr></table>'
    )
    if html and '</body>' in html:
        return html.replace('</body>', footer + '</body>')
    return (html or '') + footer


def send_campaign_email(to_emails, subject, html_content,
                        from_email=None, from_name=None, reply_to=None,
                        sender_config=None, unsubscribe_url=None):
    """
    Send an HTML email. If `sender_config` is given, open a fresh SMTP
    connection with those credentials (per-user); otherwise use the env
    SMTP backend (the legacy single-Brevo path).

    Args:
        to_emails:      List of email addresses or comma-separated string.
        subject:        Email subject.
        html_content:   HTML body.
        from_email:     Sender address (default settings.DEFAULT_FROM_EMAIL).
        from_name:      Display name; combined as "Name <email>" when set.
        reply_to:       Optional list of reply-to addresses.
        sender_config:  Optional dict: {host, port, username, password, use_tls}.
                        When provided, overrides settings.EMAIL_* for this send.

    Returns:
        1 on successful submission to SMTP, 0 if `to_emails` is empty.
        Raises on SMTP error.
    """
    if not to_emails:
        return 0
    if isinstance(to_emails, str):
        to_emails = [e.strip() for e in to_emails.split(',') if e.strip()]
    else:
        to_emails = [e.strip() for e in to_emails if e and str(e).strip()]

    from_addr = (from_email or getattr(settings, 'DEFAULT_FROM_EMAIL', 'noreply@example.com')).strip()
    clean_name = _clean_display_name(from_name)
    # formataddr quotes the display name when it contains special chars,
    # so we never produce a header that Django parses as a comma-list.
    from_header = formataddr((clean_name, from_addr)) if clean_name else from_addr

    # Decide which SMTP credentials to use
    if sender_config:
        smtp_host = sender_config.get('host')
        smtp_port = int(sender_config.get('port') or 587)
        smtp_user = sender_config.get('username') or ''
        smtp_pass = sender_config.get('password') or ''
        smtp_tls  = bool(sender_config.get('use_tls', True))
        smtp_ssl  = bool(sender_config.get('use_ssl', False))
        if smtp_ssl:
            smtp_tls = False
        connection = get_connection(
            backend='django.core.mail.backends.smtp.EmailBackend',
            host=smtp_host,
            port=smtp_port,
            username=smtp_user,
            password=smtp_pass,
            use_tls=smtp_tls,
            use_ssl=smtp_ssl,
            fail_silently=False,
        )
        config_label = 'PER-SENDER'
    else:
        smtp_host = getattr(settings, 'EMAIL_HOST', '?')
        smtp_port = getattr(settings, 'EMAIL_PORT', '?')
        smtp_user = getattr(settings, 'EMAIL_HOST_USER', '')
        smtp_pass = getattr(settings, 'EMAIL_HOST_PASSWORD', '')
        smtp_tls  = getattr(settings, 'EMAIL_USE_TLS', '?')
        connection = None  # let Django build from settings
        config_label = 'ENV-DEFAULT'

    # Inject the unsubscribe footer into the HTML *before* logging length so
    # the printed size reflects what actually goes on the wire.
    final_html = _append_unsubscribe_footer(html_content, unsubscribe_url)

    # RFC 2369 + RFC 8058 headers — provider-independent. Gmail/Outlook see
    # these and surface a one-click "Unsubscribe" button at the top of the
    # message regardless of which SMTP relay we used to send it.
    extra_headers = {}
    if unsubscribe_url:
        extra_headers['List-Unsubscribe'] = f'<{unsubscribe_url}>'
        extra_headers['List-Unsubscribe-Post'] = 'List-Unsubscribe=One-Click'

    print('=' * 70, flush=True)
    print(f'[EMAIL SEND ATTEMPT] mode={config_label}', flush=True)
    print(f'  SMTP_HOST     : {smtp_host}', flush=True)
    print(f'  SMTP_PORT     : {smtp_port}', flush=True)
    print(f'  SMTP_USE_TLS  : {smtp_tls}', flush=True)
    print(f'  SMTP_USER     : {_mask(smtp_user)}', flush=True)
    print(f'  SMTP_PASSWORD : {_mask(smtp_pass)}', flush=True)
    print(f'  FROM          : {from_header}', flush=True)
    print(f'  TO            : {to_emails}', flush=True)
    print(f'  SUBJECT       : {subject}', flush=True)
    print(f'  HTML LENGTH   : {len(final_html or "")} chars', flush=True)
    print(f'  UNSUB URL     : {unsubscribe_url or "<none>"}', flush=True)

    safe_reply_to = []
    for r in (reply_to or []):
        r = (r or '').strip()
        if r and ',' not in r and '<' not in r and '\n' not in r:
            safe_reply_to.append(r)

    msg = EmailMultiAlternatives(
        subject=subject,
        body=(final_html or '')[:500] or '(No plain text)',
        from_email=from_header,
        to=to_emails,
        reply_to=safe_reply_to,
        connection=connection,
        headers=extra_headers or None,
    )
    msg.attach_alternative(final_html, 'text/html')

    try:
        result = msg.send(fail_silently=False)
        print(f'[EMAIL SEND OK] msg.send() returned: {result}', flush=True)
        print('=' * 70, flush=True)
        return 1
    except Exception as e:
        print('[EMAIL SEND FAILED]', flush=True)
        print(f'  Exception type : {type(e).__name__}', flush=True)
        print(f'  Exception msg  : {e}', flush=True)
        print('  --- Full traceback ---', flush=True)
        traceback.print_exc()
        print('=' * 70, flush=True)
        raise
