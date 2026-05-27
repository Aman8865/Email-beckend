"""
Symmetric encryption for sensitive sender fields (SMTP password, OAuth secret).

Uses Fernet (cryptography library) keyed on settings.FIRNET_KEY
(env var: SMTP_FERNET_KEY). The unsubscribe-token module reuses
the same key so deployments only manage one secret.

Usage:
    from campaigns.sender_crypto import encrypt, decrypt

    cipher = encrypt('my-app-password')   # store this in DB
    plain  = decrypt(cipher)              # retrieve at send time
"""
import os
from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings


def _get_fernet():
    """Return a Fernet instance using FIRNET_KEY from settings or env."""
    key = getattr(settings, 'FIRNET_KEY', None) or os.environ.get('FIRNET_KEY')
    if not key:
        raise RuntimeError(
            'FIRNET_KEY is not configured. Set it in .env.email_backend '
            'or in Django settings before encrypting sender credentials.'
        )
    if isinstance(key, str):
        key = key.encode()
    return Fernet(key)


def encrypt(plaintext):
    """
    Encrypt a string. Returns ciphertext as a UTF-8 string suitable for
    storing in a Django TextField.
    """
    if plaintext is None:
        return ''
    if not isinstance(plaintext, str):
        plaintext = str(plaintext)
    if plaintext == '':
        return ''
    f = _get_fernet()
    return f.encrypt(plaintext.encode('utf-8')).decode('ascii')


def decrypt(ciphertext):
    """
    Decrypt a string previously returned by encrypt(). Returns plaintext.
    Returns '' if the input is empty/None or cannot be decrypted (legacy/corrupt).
    """
    if not ciphertext:
        return ''
    f = _get_fernet()
    try:
        token = ciphertext.encode('ascii') if isinstance(ciphertext, str) else ciphertext
        return f.decrypt(token).decode('utf-8')
    except InvalidToken:
        # Don't raise — caller should treat as "no usable password" and fail the send
        return ''
