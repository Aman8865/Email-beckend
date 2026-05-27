from django.contrib import admin
from django.utils.safestring import mark_safe

from .models import EmailTemplate, EmailSender, UnsubscribedEmail


@admin.register(EmailTemplate)
class EmailTemplateAdmin(admin.ModelAdmin):
    list_display = ('id', 'name', 'code', 'message_type', 'created_at')
    search_fields = ('name', 'code')


@admin.register(EmailSender)
class EmailSenderAdmin(admin.ModelAdmin):
    """
    SMTP credentials. Password is Fernet-encrypted; only a "Set" / "Empty"
    indicator is shown in admin (never the plaintext or ciphertext).
    """
    list_display = (
        'id', 'label', 'provider', 'email_address',
        'smtp_host', 'smtp_port', 'smtp_use_tls',
        'verified_badge', 'is_default', 'created_at',
    )
    list_filter = ('provider', 'verified', 'is_default', 'smtp_use_tls')
    search_fields = ('email_address', 'label', 'smtp_host', 'smtp_username')
    readonly_fields = (
        'smtp_password_status', 'client_secret_status',
        'verified', 'last_verified_at',
        'created_at', 'updated_at',
    )
    fieldsets = (
        ('Identity', {
            'fields': ('project_id', 'label', 'provider', 'email_address', 'is_default'),
        }),
        ('SMTP (used for sending)', {
            'fields': ('smtp_host', 'smtp_port', 'smtp_username', 'smtp_password_status', 'smtp_use_tls', 'smtp_use_ssl'),
        }),
        ('IMAP (for future inbound)', {
            'fields': ('imap_host', 'imap_port'),
            'classes': ('collapse',),
        }),
        ('OAuth (Phase 2)', {
            'fields': ('client_id', 'client_secret_status'),
            'classes': ('collapse',),
        }),
        ('Status', {
            'fields': ('verified', 'last_verified_at', 'created_at', 'updated_at'),
        }),
    )
    ordering = ('-created_at',)

    def verified_badge(self, obj):
        if obj.verified:
            return mark_safe('<span style="color: #15803d; font-weight: 600;">&#10003; Verified</span>')
        return mark_safe('<span style="color: #b91c1c;">&#9888; Unverified</span>')
    verified_badge.short_description = 'Verified'

    def smtp_password_status(self, obj):
        return 'Set (encrypted)' if obj.smtp_password_enc else 'Empty'
    smtp_password_status.short_description = 'SMTP Password'

    def client_secret_status(self, obj):
        return 'Set (encrypted)' if obj.client_secret_enc else 'Empty'
    client_secret_status.short_description = 'Client Secret'


@admin.register(UnsubscribedEmail)
class UnsubscribedEmailAdmin(admin.ModelAdmin):
    """
    Global unsubscribe list. Rows are written by the public unsubscribe
    endpoint (footer link or Gmail one-click). Operators can also add a row
    manually here for compliance follow-ups.
    """
    list_display = (
        'id', 'email', 'source_badge', 'campaign_id',
        'unsubscribed_at',
    )
    list_filter = ('source', 'unsubscribed_at')
    search_fields = ('email', 'campaign_id', 'ip_address')
    readonly_fields = ('unsubscribed_at',)
    ordering = ('-unsubscribed_at',)
    fieldsets = (
        ('Recipient', {
            'fields': ('email', 'campaign_id', 'source'),
        }),
        ('Audit', {
            'fields': ('unsubscribed_at', 'user_agent', 'ip_address'),
        }),
    )

    def source_badge(self, obj):
        colors = {
            'link':           '#2563eb',
            'gmail-oneclick': '#7c3aed',
            'manual':         '#6b7280',
            'admin':          '#b45309',
        }
        color = colors.get(obj.source, '#6b7280')
        return mark_safe(
            f'<span style="background:{color};color:#fff;padding:2px 8px;'
            f'border-radius:10px;font-size:11px;">{obj.get_source_display()}</span>'
        )
    source_badge.short_description = 'Source'


# Note: Campaign master records moved to ClickHouse — no Django admin for them.
# Use the API at /api/campaigns/ or query ClickHouse directly.
