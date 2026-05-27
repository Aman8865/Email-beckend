"""
Verify a set of SMTP credentials by opening a real connection,
EHLO + STARTTLS (if TLS) + AUTH LOGIN + QUIT.

If anything fails, returns (False, error_message). Used by the
EmailSenderViewSet "verify" action — only a verified sender should
be considered usable for sending campaigns.
"""
import smtplib
import ssl
import socket


def verify_smtp(host, port, username, password, use_tls=True, use_ssl=False, timeout=10):
    """
    Attempt to log in to the given SMTP server. Returns (ok, error_str).

    - host:      e.g. 'smtp.gmail.com'
    - port:      e.g. 587 (STARTTLS) or 465 (SSL)
    - username:  full email or SMTP login id
    - password:  app password (plaintext — caller already decrypted)
    - use_tls:   True for STARTTLS on port 587
    - use_ssl:   True for implicit SSL on port 465 (auto-detected if port==465)
    - timeout:   seconds before giving up

    Designed to be safe to call from a synchronous request handler
    (always returns; never hangs the worker beyond `timeout`).
    """
    if not host or not port or not username or password is None:
        return False, 'host, port, username and password are all required'

    port = int(port)
    use_ssl = bool(use_ssl) or (port == 465)

    try:
        if use_ssl:
            context = ssl.create_default_context()
            smtp = smtplib.SMTP_SSL(host, port, timeout=timeout, context=context)
        else:
            smtp = smtplib.SMTP(host, port, timeout=timeout)
    except (socket.gaierror, socket.timeout, OSError, ssl.SSLError) as e:
        return False, f'Could not connect to {host}:{port} — {e}'

    try:
        smtp.ehlo()
        if use_tls and not use_ssl:
            try:
                context = ssl.create_default_context()
                smtp.starttls(context=context)
                smtp.ehlo()
            except (smtplib.SMTPException, ssl.SSLError, socket.timeout) as e:
                return False, f'TLS handshake failed: {e}'

        try:
            smtp.login(username, password)
        except smtplib.SMTPAuthenticationError as e:
            # Code 535/534/530 etc. — credentials invalid
            return False, f'Authentication failed: {e.smtp_error.decode("utf-8", errors="replace") if isinstance(e.smtp_error, bytes) else e.smtp_error}'
        except smtplib.SMTPException as e:
            return False, f'SMTP error during login: {e}'

        return True, ''
    finally:
        try:
            smtp.quit()
        except Exception:
            pass
