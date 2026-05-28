from django.conf import settings
from django.db import models


class EmailSender(models.Model):
    """
    SMTP credentials for sending campaigns.

    `smtp_password_enc` and `client_secret_enc` are Fernet-encrypted
    (key: settings.FIRNET_KEY); never stored in plaintext.

    At campaign send time, `tasks.send_single_email` looks up the
    EmailSender referenced by `email_campaigns.sender_id` and uses
    its credentials instead of the global env Brevo SMTP.

    No-auth backend: there is no tenant scoping — senders are global.
    """

    PROVIDER_CHOICES = [
        ('gmail',   'Gmail / Google Workspace'),
        ('outlook', 'Outlook / Microsoft 365'),
        ('zoho',    'Zoho Mail'),
        ('custom',  'Custom IMAP/SMTP'),
    ]

    # Internal FK to the User row (admin lookups, get_queryset filter).
    owner             = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='owned_senders'
    )
    # External-facing owner identifier — snapshot of owner.user_id (UUID).
    # Useful in exports / logs where you don't want to leak the numeric DB id.
    user_id           = models.UUIDField(null=True, blank=True, db_index=True)
    project_id        = models.IntegerField(null=True, blank=True)
    label             = models.CharField(max_length=100, blank=True)
    provider          = models.CharField(max_length=20, choices=PROVIDER_CHOICES, default='custom')
    email_address     = models.EmailField()

    # SMTP — used for sending
    smtp_host         = models.CharField(max_length=255)
    smtp_port         = models.PositiveIntegerField(default=587)
    smtp_username     = models.CharField(max_length=255)
    smtp_password_enc = models.TextField()                              # Fernet ciphertext
    smtp_use_tls      = models.BooleanField(default=True)
    smtp_use_ssl      = models.BooleanField(default=False)

    # IMAP — stored for future inbound (replies/bounces). Not required for send.
    imap_host         = models.CharField(max_length=255, blank=True)
    imap_port         = models.PositiveIntegerField(null=True, blank=True)

    # OAuth fields (Phase 2 — kept nullable so the schema is forward-compatible)
    client_id         = models.CharField(max_length=255, blank=True)
    client_secret_enc = models.TextField(blank=True)

    verified          = models.BooleanField(default=False)
    last_verified_at  = models.DateTimeField(null=True, blank=True)
    is_default        = models.BooleanField(default=False)

    # Daily send quota (rolling 24 hr per UTC day). Counter lives in Redis
    # under key `smtp_quota:<sender_id>:<YYYY-MM-DD>` and auto-expires after
    # 48 hr. Set to 0 to disable the limit for this sender.
    daily_limit       = models.PositiveIntegerField(default=295)

    created_at        = models.DateTimeField(auto_now_add=True)
    updated_at        = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'email_senders'
        indexes = [
            models.Index(fields=['email_address']),
            models.Index(fields=['is_default']),
        ]

    def __str__(self):
        return f'{self.label or self.email_address} ({self.provider})'


class EmailTemplate(models.Model):
    """
    Email template — drag-drop builder output.
    Lives in PostgreSQL because templates are CRUD-heavy (frequent edits).

    Scoped per-owner; admins see all.
    """
    # Internal FK to the User row (admin lookups, get_queryset filter).
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='owned_templates'
    )
    # External-facing owner identifier — snapshot of owner.user_id (UUID).
    user_id = models.UUIDField(null=True, blank=True, db_index=True)
    name = models.CharField(max_length=200)
    code = models.CharField(max_length=200, blank=True)
    description = models.TextField(blank=True)
    content = models.TextField(blank=True)
    message_type = models.CharField(max_length=32, default='email')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=['-created_at']),
        ]

    def __str__(self):
        return self.name


class UnsubscribedEmail(models.Model):
    """
    Global unsubscribe list. When a recipient clicks the unsubscribe link or
    Gmail's one-click button, an entry lands here. Future campaigns skip these
    addresses automatically.

    No-auth backend: a single global opt-out list (no per-tenant scoping).
    """

    SOURCE_CHOICES = [
        ('link',           'Footer link'),
        ('gmail-oneclick', 'Gmail one-click'),
        ('manual',         'Manual (recipient request)'),
        ('admin',          'Admin action'),
    ]

    email           = models.EmailField(unique=True)
    campaign_id     = models.CharField(max_length=64, blank=True)
    source          = models.CharField(max_length=20, choices=SOURCE_CHOICES, default='link')
    unsubscribed_at = models.DateTimeField(auto_now_add=True)
    user_agent      = models.CharField(max_length=255, blank=True)
    ip_address      = models.GenericIPAddressField(null=True, blank=True)

    class Meta:
        db_table = 'unsubscribed_emails'
        indexes = [
            models.Index(fields=['email']),
        ]

    def __str__(self):
        return self.email
