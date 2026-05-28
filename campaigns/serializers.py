from rest_framework import serializers
from .models import EmailTemplate, EmailSender
from .sender_crypto import encrypt


# ---------------------------------------------------------------------------
# Campaign — plain Serializer (data lives in ClickHouse, not Django ORM)
# ---------------------------------------------------------------------------

SCHEDULE_TYPE_CHOICES = [('immediate', 'immediate'), ('scheduled', 'scheduled'), ('recurring', 'recurring')]
STATUS_CHOICES = [
    ('draft', 'draft'), ('queued', 'queued'), ('sending', 'sending'),
    ('complete', 'complete'), ('failed', 'failed'), ('scheduled', 'scheduled'), ('deleted', 'deleted'),
]


class CampaignSerializer(serializers.Serializer):
    """
    Validates incoming campaign data; the actual storage is ClickHouse
    (see campaigns.clickhouse_models.EmailCampaignCH).

    Read-only fields are populated by the view from ClickHouse rows.
    """
    id = serializers.CharField(read_only=True)
    campaign_name = serializers.CharField(max_length=200)
    subject = serializers.CharField(max_length=200, allow_blank=True, default='')
    template = serializers.IntegerField(required=False, allow_null=True, default=None)
    template_id = serializers.IntegerField(required=False, default=0)
    body_html = serializers.CharField(allow_blank=True, default='', required=False)
    from_name = serializers.CharField(max_length=100, allow_blank=True, default='')
    from_email = serializers.CharField(max_length=200, allow_blank=True, default='')
    reply_to = serializers.CharField(max_length=200, allow_blank=True, default='', required=False)
    sender_id = serializers.CharField(max_length=64, allow_blank=True, default='')
    schedule_type = serializers.ChoiceField(choices=SCHEDULE_TYPE_CHOICES, default='immediate')
    scheduled_at = serializers.DateTimeField(required=False, allow_null=True, default=None)
    scheduled_date = serializers.DateField(required=False, allow_null=True, default=None)
    scheduled_time = serializers.TimeField(required=False, allow_null=True, default=None)
    recurrence_frequency = serializers.CharField(allow_blank=True, default='', required=False)
    recurrence_time = serializers.TimeField(required=False, allow_null=True, default=None)
    status = serializers.ChoiceField(choices=STATUS_CHOICES, default='draft', required=False)

    # Read-only stats
    email_count = serializers.IntegerField(read_only=True)
    created_at = serializers.CharField(read_only=True)
    updated_at = serializers.CharField(read_only=True)

    def validate(self, attrs):
        # from_email must be a valid email — reject "manish" (just username)
        from_email = (attrs.get('from_email') or '').strip()
        if from_email:
            import re
            if not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', from_email):
                raise serializers.ValidationError({
                    'from_email': f'"{from_email}" is not a valid email address. '
                                  'Use full format like "name@example.com".'
                })

        # reply_to: same regex as from_email when non-empty. Empty string means
        # "no Reply-To header" — replies fall through to the From: address.
        reply_to = (attrs.get('reply_to') or '').strip()
        if reply_to:
            import re
            if not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', reply_to):
                raise serializers.ValidationError({
                    'reply_to': f'"{reply_to}" is not a valid email address. '
                                'Use full format like "name@example.com", or leave blank.'
                })
            attrs['reply_to'] = reply_to  # store the trimmed value

        # Normalize: frontend sends 'template' (FK style); we store as template_id (Int64)
        if attrs.get('template') is not None:
            attrs['template_id'] = int(attrs.pop('template'))
        elif 'template' in attrs:
            attrs.pop('template', None)

        # Resolve scheduled_at — frontend should send ISO 8601 with TZ (preferred).
        # Fallback only if scheduled_at not given: combine date+time treating them as
        # the server's local timezone (NOT UTC — that was the prior bug).
        if attrs.get('scheduled_at') is None and attrs.get('scheduled_date') and attrs.get('scheduled_time'):
            from datetime import datetime
            from django.utils import timezone as dj_tz
            d, t = attrs['scheduled_date'], attrs['scheduled_time']
            naive = datetime.combine(d, t)
            # Make aware in current Django TIME_ZONE (UTC by our setting), then store
            attrs['scheduled_at'] = dj_tz.make_aware(naive, dj_tz.get_current_timezone())

        # Normalize timezone — ClickHouse column is DateTime64(3, 'UTC')
        if attrs.get('scheduled_at') is not None:
            from django.utils import timezone as dj_tz
            from datetime import timezone as py_tz
            sa = attrs['scheduled_at']
            if sa.tzinfo is None:
                sa = dj_tz.make_aware(sa, dj_tz.get_current_timezone())
            # Convert to UTC and strip tzinfo for ClickHouse driver (which expects naive UTC)
            attrs['scheduled_at'] = sa.astimezone(py_tz.utc).replace(tzinfo=None)

        # Drop fields that don't exist in ClickHouse schema
        for k in ('scheduled_date', 'scheduled_time', 'recurrence_frequency', 'recurrence_time'):
            attrs.pop(k, None)

        return attrs


# ---------------------------------------------------------------------------
# EmailTemplate — unchanged, still in PostgreSQL
# ---------------------------------------------------------------------------

class EmailTemplateSerializer(serializers.ModelSerializer):
    class Meta:
        model = EmailTemplate
        fields = [
            'id',
            'user_id',
            'name',
            'code',
            'description',
            'content',
            'message_type',
            'created_at',
            'updated_at',
        ]
        read_only_fields = ['id', 'user_id', 'created_at', 'updated_at']


# ---------------------------------------------------------------------------
# EmailSender — per-user SMTP credentials (encrypted at rest)
# ---------------------------------------------------------------------------

class EmailSenderSerializer(serializers.ModelSerializer):
    """
    Read paths NEVER expose the encrypted password. Write paths accept a
    plaintext `smtp_password` (and optional `client_secret`) which is
    encrypted via Fernet before saving.
    """
    # Write-only inputs (plaintext from form)
    smtp_password = serializers.CharField(write_only=True, required=False, allow_blank=True)
    client_secret = serializers.CharField(write_only=True, required=False, allow_blank=True)

    # Optional flag — when true, view runs SMTP test before persisting.
    verify = serializers.BooleanField(write_only=True, required=False, default=False)

    # Read-only flag so frontend can show "password set" without exposing it
    password_set = serializers.SerializerMethodField()
    # Today's usage counter (UTC day) — pulled live from Redis
    sent_today   = serializers.SerializerMethodField()
    # Owner snapshot — admin UI uses this to group senders by user.
    owner_info   = serializers.SerializerMethodField()

    class Meta:
        model = EmailSender
        fields = [
            'id',
            'user_id',
            'label',
            'provider',
            'email_address',
            'smtp_host',
            'smtp_port',
            'smtp_username',
            'smtp_password',          # write-only
            'smtp_use_tls',
            'smtp_use_ssl',
            'imap_host',
            'imap_port',
            'client_id',
            'client_secret',          # write-only
            'verify',                 # write-only flag
            'password_set',           # read-only computed
            'verified',
            'last_verified_at',
            'is_default',
            'daily_limit',
            'sent_today',             # read-only computed (Redis)
            'owner_info',             # read-only computed (admin only)
            'created_at',
            'updated_at',
        ]
        read_only_fields = [
            'id', 'user_id', 'verified', 'last_verified_at',
            'created_at', 'updated_at', 'password_set', 'sent_today',
            'owner_info',
        ]

    def get_password_set(self, obj):
        return bool(obj.smtp_password_enc)

    def get_sent_today(self, obj):
        from .quota import get_sent_today
        return get_sent_today(obj.id)

    def get_owner_info(self, obj):
        u = obj.owner
        if not u:
            return None
        return {
            'id':        u.id,
            'user_id':   str(u.user_id) if getattr(u, 'user_id', None) else None,
            'email':     getattr(u, 'email', '') or '',
            'full_name': getattr(u, 'full_name', '') or '',
        }

    def validate_email_address(self, value):
        v = (value or '').strip()
        import re
        if not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', v):
            raise serializers.ValidationError(
                f'"{value}" is not a valid email address.'
            )
        return v

    def validate(self, attrs):
        # On create, smtp_password is required
        if self.instance is None and not attrs.get('smtp_password'):
            raise serializers.ValidationError({'smtp_password': 'This field is required.'})
        return attrs

    def create(self, validated_data):
        validated_data.pop('verify', None)
        password = validated_data.pop('smtp_password', '')
        client_secret = validated_data.pop('client_secret', '')
        validated_data['smtp_password_enc'] = encrypt(password)
        if client_secret:
            validated_data['client_secret_enc'] = encrypt(client_secret)
        return super().create(validated_data)

    def update(self, instance, validated_data):
        validated_data.pop('verify', None)
        # Only re-encrypt if a new password was provided
        password = validated_data.pop('smtp_password', None)
        client_secret = validated_data.pop('client_secret', None)
        # Detect credential changes — old verification no longer applies. The
        # frontend's auto-verify call will flip this back to True if the new
        # creds work; otherwise stale `verified=True` could mislead campaigns.
        creds_changed = (
            (password is not None and password != '')
            or ('smtp_host' in validated_data and validated_data['smtp_host'] != instance.smtp_host)
            or ('smtp_username' in validated_data and validated_data['smtp_username'] != instance.smtp_username)
        )
        if creds_changed:
            instance.verified = False
            instance.last_verified_at = None
        if password is not None and password != '':
            instance.smtp_password_enc = encrypt(password)
        if client_secret is not None and client_secret != '':
            instance.client_secret_enc = encrypt(client_secret)
        for k, v in validated_data.items():
            setattr(instance, k, v)
        instance.save()
        return instance

